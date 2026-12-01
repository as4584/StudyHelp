"""LiveKit Egress over Twirp (mocked transport), egress payload parsing, webhook signatures and
the recording switch."""

import base64
import hashlib
import json
import time

import httpx
import jwt
import pytest

from app.core.config import Settings
from app.providers.video import (
    LiveKitProvider,
    S3Target,
    VideoError,
    parse_egress,
    verify_webhook,
)
from tests.unit.test_video_provider import SECRET, lk_settings

S3 = S3Target("https://s3.example.test", "us-east-1", "AK", "SK", "session-recordings")


def mock(responses: list[dict]) -> tuple[LiveKitProvider, list[httpx.Request]]:  # type: ignore[type-arg]
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json=responses.pop(0))

    return LiveKitProvider(lk_settings(), transport=httpx.MockTransport(handler)), seen


def grant(req: httpx.Request) -> dict:  # type: ignore[type-arg]
    tok = req.headers["Authorization"].removeprefix("Bearer ")
    return jwt.decode(tok, SECRET, algorithms=["HS256"])["video"]  # type: ignore[no-any-return]


async def test_start_requests_a_mixed_mp4_room_composite_to_s3() -> None:
    p, seen = mock([{"egress_id": "EG_1", "status": "EGRESS_STARTING", "room_name": "room_a"}])
    info = await p.start_recording("room_a", "task/x.mp4", S3)
    assert info.egress_id == "EG_1" and info.room == "room_a"
    (req,) = seen
    assert req.url.path == "/twirp/livekit.Egress/StartRoomCompositeEgress"
    body = json.loads(req.content)
    assert body["room_name"] == "room_a"
    assert body.get("audio_only", False) is False and body.get("video_only", False) is False
    (out,) = body["file_outputs"]
    assert out["file_type"] == "MP4" and out["filepath"] == "task/x.mp4"
    assert out["s3"] == {
        "access_key": "AK",
        "secret": "SK",
        "region": "us-east-1",
        "endpoint": "https://s3.example.test",
        "bucket": "session-recordings",
        "force_path_style": True,
    }
    assert grant(req) == {"roomRecord": True}


async def test_start_without_an_egress_id_is_an_error() -> None:
    p, _ = mock([{}])
    with pytest.raises(VideoError):
        await p.start_recording("room_a", "x.mp4", S3)


async def test_stop_and_list() -> None:
    p, seen = mock([{}, {"items": [{"egressId": "EG_1", "status": "EGRESS_COMPLETE"}]}, {}])
    await p.stop_recording("EG_1")
    info = await p.get_recording("EG_1")
    assert info is not None and info.finished and info.succeeded
    assert await p.get_recording("EG_2") is None
    assert [r.url.path for r in seen] == [
        "/twirp/livekit.Egress/StopEgress",
        "/twirp/livekit.Egress/ListEgress",
        "/twirp/livekit.Egress/ListEgress",
    ]
    assert json.loads(seen[0].content) == {"egress_id": "EG_1"}
    assert all(grant(r) == {"roomRecord": True} for r in seen)


async def test_server_errors_become_video_errors() -> None:
    p = LiveKitProvider(lk_settings(), transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    with pytest.raises(VideoError):
        await p.start_recording("room_a", "x.mp4", S3)


def test_parse_egress_reads_both_json_styles_and_nanoseconds() -> None:
    a = parse_egress(
        {
            "egressId": "EG_1",
            "status": "EGRESS_COMPLETE",
            "roomName": "room_a",
            "fileResults": [{"duration": "90500000000", "size": "2048"}],
        }
    )
    assert (a.egress_id, a.room, a.duration_s, a.size_bytes) == ("EG_1", "room_a", 90, 2048)
    b = parse_egress({"egress_id": "EG_2", "status": "EGRESS_FAILED", "error": "boom"})
    assert b.finished and not b.succeeded and b.error == "boom" and b.duration_s is None
    assert not parse_egress({"egress_id": "EG_3", "status": "EGRESS_ACTIVE"}).finished
    assert parse_egress({"egress_id": "EG_4", "status": "EGRESS_LIMIT_REACHED"}).succeeded
    assert not parse_egress({"egress_id": "EG_5", "status": "EGRESS_ABORTED"}).succeeded


def _sig(body: bytes, *, key: str = "APIkey123", secret: str = SECRET) -> str:
    digest = base64.b64encode(hashlib.sha256(body).digest()).decode()
    now = int(time.time())
    return jwt.encode({"iss": key, "nbf": now, "exp": now + 60, "sha256": digest}, secret)


def test_webhook_signature() -> None:
    body = b'{"event":"egress_ended"}'
    assert verify_webhook("APIkey123", SECRET, body, f"Bearer {_sig(body)}")
    assert verify_webhook("APIkey123", SECRET, body, _sig(body))
    assert not verify_webhook("APIkey123", SECRET, body + b" ", _sig(body))
    assert not verify_webhook("APIkey123", SECRET, body, _sig(body, key="other"))
    assert not verify_webhook("APIkey123", SECRET, body, _sig(body, secret="t" * 40))
    assert not verify_webhook("APIkey123", SECRET, body, "")
    assert not verify_webhook("APIkey123", "", body, _sig(body))


def test_recording_needs_the_switch_video_and_every_s3_value() -> None:
    full = {
        "recording_enabled": True,
        "recording_s3_endpoint": "https://s3.example.test",
        "recording_s3_region": "us-east-1",
        "recording_s3_access_key": "AK",
        "recording_s3_secret": "SK",
    }
    assert lk_settings(**full).recording_active
    assert not lk_settings(**{**full, "recording_enabled": False}).recording_active
    assert not lk_settings(**{**full, "video_enabled": False}).recording_active
    for k in ("recording_s3_endpoint", "recording_s3_region", "recording_s3_access_key"):
        assert not lk_settings(**{**full, k: ""}).recording_active
    assert not lk_settings(**{**full, "recording_s3_secret": ""}).recording_active
    assert not lk_settings(**{**full, "recording_s3_bucket": ""}).recording_active
    assert Settings(environment="test").recording_active is False  # type: ignore[call-arg]
    assert Settings(environment="test").recording_retention_days == 90  # type: ignore[call-arg]
