"""Video providers. The SFU carries the media; this API only signs room credentials.

LiveKit access tokens are HS256 JWTs (iss = API key, sub = participant identity, `video` =
grant), so they are minted locally with PyJWT: no SDK dependency and no network call per join.
"""

import base64
import hashlib
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Protocol

import httpx
import jwt

from app.core.config import Settings, get_settings

# What a tutoring participant may publish: their camera, mic and a screen share (with its audio).
PUBLISH_SOURCES = ["camera", "microphone", "screen_share", "screen_share_audio"]

FAKE_API_KEY = "fake-video-key"
FAKE_API_SECRET = "fake-video-secret-for-tests-and-demo-only"  # noqa: S105  (not a credential)


class VideoError(Exception):
    pass


def _sign(api_key: str, api_secret: str, claims: dict[str, Any], *, ttl_s: int, now: int) -> str:
    return jwt.encode(
        {"iss": api_key, "nbf": now, "exp": now + ttl_s, **claims}, api_secret, algorithm="HS256"
    )


def mint_livekit_token(
    api_key: str,
    api_secret: str,
    *,
    room: str,
    identity: str,
    name: str,
    metadata: str,
    ttl_s: int,
    now: int | None = None,
) -> str:
    grant = {
        "room": room,
        "roomJoin": True,
        "canPublish": True,
        "canSubscribe": True,
        "canPublishData": True,  # shared-whiteboard strokes between the two parties
        "canPublishSources": PUBLISH_SOURCES,
        "canUpdateOwnMetadata": False,
    }
    claims = {"sub": identity, "name": name, "metadata": metadata, "video": grant}
    return _sign(
        api_key, api_secret, claims, ttl_s=ttl_s, now=int(time.time()) if now is None else now
    )


FINISHED = {"EGRESS_COMPLETE", "EGRESS_FAILED", "EGRESS_ABORTED", "EGRESS_LIMIT_REACHED"}
SUCCEEDED = {"EGRESS_COMPLETE", "EGRESS_LIMIT_REACHED"}


@dataclass(frozen=True)
class EgressInfo:
    """What this API needs from a LiveKit EgressInfo (Twirp JSON or webhook payload)."""

    egress_id: str
    status: str  # EGRESS_STARTING | EGRESS_ACTIVE | EGRESS_ENDING | EGRESS_COMPLETE | ...
    room: str = ""
    duration_s: int | None = None
    size_bytes: int | None = None
    error: str = ""

    @property
    def finished(self) -> bool:
        return self.status in FINISHED

    @property
    def succeeded(self) -> bool:
        return self.status in SUCCEEDED


def _pick(d: dict[str, Any], *keys: str) -> Any:
    """Twirp JSON may use proto names (egress_id) or lowerCamel (egressId); accept both."""
    for k in keys:
        if d.get(k) not in (None, ""):
            return d[k]
    return None


def parse_egress(d: dict[str, Any]) -> EgressInfo:
    files = _pick(d, "file_results", "fileResults") or []
    f = files[0] if files else (_pick(d, "file") or {})
    dur, size, status = _pick(f, "duration"), _pick(f, "size"), _pick(d, "status")
    return EgressInfo(
        egress_id=str(_pick(d, "egress_id", "egressId") or ""),
        status=status if isinstance(status, str) else "EGRESS_STARTING",
        room=str(_pick(d, "room_name", "roomName") or ""),
        duration_s=int(dur) // 1_000_000_000 if dur is not None else None,  # nanoseconds
        size_bytes=int(size) if size is not None else None,
        error=str(_pick(d, "error") or ""),
    )


def verify_webhook(api_key: str, api_secret: str, body: bytes, authorization: str) -> bool:
    """LiveKit signs webhooks with a JWT (iss = API key) whose `sha256` claim is the base64
    SHA-256 of the raw body. Both must match, or the event is ignored."""
    token = authorization.removeprefix("Bearer ").strip()
    if not token or not api_secret:
        return False
    try:
        claims = jwt.decode(token, api_secret, algorithms=["HS256"], options={"verify_nbf": False})
    except jwt.PyJWTError:
        return False
    digest = base64.b64encode(hashlib.sha256(body).digest()).decode()
    return claims.get("iss") == api_key and claims.get("sha256") == digest


@dataclass(frozen=True)
class S3Target:
    endpoint: str
    region: str
    access_key: str
    secret: str
    bucket: str


class VideoProvider(Protocol):
    name: str
    public_url: str

    def join_token(
        self, *, room: str, identity: str, name: str, metadata: str, ttl_s: int
    ) -> str: ...

    async def close_room(self, room: str) -> None: ...

    async def start_recording(self, room: str, filepath: str, s3: S3Target) -> EgressInfo: ...

    async def stop_recording(self, egress_id: str) -> None: ...

    async def get_recording(self, egress_id: str) -> EgressInfo | None: ...

    def verify_webhook(self, body: bytes, authorization: str) -> bool: ...


class LiveKitProvider:
    name = "livekit"

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self._s = settings
        self._transport = transport
        self.public_url = settings.livekit_public_url

    def join_token(self, *, room: str, identity: str, name: str, metadata: str, ttl_s: int) -> str:
        return mint_livekit_token(
            self._s.livekit_api_key,
            self._s.livekit_api_secret,
            room=room,
            identity=identity,
            name=name,
            metadata=metadata,
            ttl_s=ttl_s,
        )

    async def _twirp(self, method: str, body: dict[str, Any], grant: dict[str, Any]) -> Any:
        admin = _sign(
            self._s.livekit_api_key,
            self._s.livekit_api_secret,
            {"video": grant},
            ttl_s=60,
            now=int(time.time()),
        )
        url = f"{self._s.livekit_url.rstrip('/')}/twirp/livekit.{method}"
        try:
            async with httpx.AsyncClient(
                timeout=10.0, transport=self._transport, trust_env=False
            ) as client:
                resp = await client.post(
                    url, json=body, headers={"Authorization": f"Bearer {admin}"}
                )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise VideoError(f"livekit: {type(exc).__name__}") from exc
        return resp.json() if resp.content else {}

    async def close_room(self, room: str) -> None:
        """Disconnect everyone and free the room (RoomService.DeleteRoom over Twirp)."""
        grant = {"room": room, "roomCreate": True}
        await self._twirp("RoomService/DeleteRoom", {"room": room}, grant)

    async def start_recording(self, room: str, filepath: str, s3: S3Target) -> EgressInfo:
        """Egress.StartRoomCompositeEgress: one mixed audio+video MP4 written to S3."""
        body = {
            "room_name": room,
            "layout": "speaker",
            "file_outputs": [
                {
                    "file_type": "MP4",
                    "filepath": filepath,
                    "s3": {
                        "access_key": s3.access_key,
                        "secret": s3.secret,
                        "region": s3.region,
                        "endpoint": s3.endpoint,
                        "bucket": s3.bucket,
                        "force_path_style": True,
                    },
                }
            ],
        }
        data = await self._twirp("Egress/StartRoomCompositeEgress", body, {"roomRecord": True})
        info = parse_egress(data)
        if not info.egress_id:
            raise VideoError("livekit: egress started without an id")
        return info

    async def stop_recording(self, egress_id: str) -> None:
        await self._twirp("Egress/StopEgress", {"egress_id": egress_id}, {"roomRecord": True})

    async def get_recording(self, egress_id: str) -> EgressInfo | None:
        data = await self._twirp(
            "Egress/ListEgress", {"egress_id": egress_id}, {"roomRecord": True}
        )
        items = data.get("items") or []
        return parse_egress(items[0]) if items else None

    def verify_webhook(self, body: bytes, authorization: str) -> bool:
        s = self._s
        return verify_webhook(s.livekit_api_key, s.livekit_api_secret, body, authorization)


class FakeVideoProvider:
    """Signs real LiveKit-shaped tokens with a public test secret; records closed rooms."""

    name = "fake"
    public_url = "wss://video.fake.invalid"

    def __init__(self) -> None:
        self.closed: list[str] = []
        self.egress: dict[str, dict[str, str]] = {}  # egress_id -> room, filepath, status
        self.fail_start = False

    def join_token(self, *, room: str, identity: str, name: str, metadata: str, ttl_s: int) -> str:
        return mint_livekit_token(
            FAKE_API_KEY,
            FAKE_API_SECRET,
            room=room,
            identity=identity,
            name=name,
            metadata=metadata,
            ttl_s=ttl_s,
        )

    async def close_room(self, room: str) -> None:
        self.closed.append(room)

    async def start_recording(self, room: str, filepath: str, s3: S3Target) -> EgressInfo:
        if self.fail_start:
            raise VideoError("livekit: fake egress failure")
        egress_id = f"EG_fake{len(self.egress) + 1:04d}"
        self.egress[egress_id] = {"room": room, "filepath": filepath, "status": "EGRESS_ACTIVE"}
        return EgressInfo(egress_id, "EGRESS_ACTIVE", room)

    async def stop_recording(self, egress_id: str) -> None:
        if egress_id in self.egress:
            self.egress[egress_id]["status"] = "EGRESS_COMPLETE"  # the fake finishes at once

    async def get_recording(self, egress_id: str) -> EgressInfo | None:
        rec = self.egress.get(egress_id)
        if rec is None:
            return None
        done = rec["status"] == "EGRESS_COMPLETE"
        return EgressInfo(
            egress_id, rec["status"], rec["room"], 60 if done else None, 1000 if done else None
        )

    def verify_webhook(self, body: bytes, authorization: str) -> bool:
        return verify_webhook(FAKE_API_KEY, FAKE_API_SECRET, body, authorization)


@lru_cache
def get_video_provider() -> VideoProvider:
    s = get_settings()
    if s.video_provider == "livekit":
        return LiveKitProvider(s)
    return FakeVideoProvider()
