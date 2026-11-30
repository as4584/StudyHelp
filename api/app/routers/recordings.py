"""Session recordings: metadata, 5-minute signed playback links, and LiveKit's egress webhook."""

import json
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status

from app.api.dependencies import SessionDep, UserDep
from app.providers.storage import StorageProvider, get_storage
from app.providers.video import VideoProvider, get_video_provider, parse_egress
from app.schemas.api import RecordingLinkOut, RecordingOut
from app.services import recordings

router = APIRouter(tags=["recordings"])
VideoDep = Annotated[VideoProvider, Depends(get_video_provider)]
StorageDep = Annotated[StorageProvider, Depends(get_storage)]


@router.get("/tasks/{task_id}/recordings", response_model=list[RecordingOut])
async def list_recordings(
    task_id: uuid.UUID, user: UserDep, session: SessionDep
) -> list[RecordingOut]:
    """Student, hired tutor, linked guardian or admin; everyone else 404."""
    rows = await recordings.list_for(session, user, task_id)
    return [RecordingOut.model_validate(r) for r in rows]


@router.post("/tasks/{task_id}/recordings/{recording_id}/link", response_model=RecordingLinkOut)
async def recording_link(
    task_id: uuid.UUID,
    recording_id: uuid.UUID,
    user: UserDep,
    session: SessionDep,
    storage: StorageDep,
) -> RecordingLinkOut:
    url, expires_at = await recordings.signed_url(session, storage, user, task_id, recording_id)
    return RecordingLinkOut(url=url, expires_at=expires_at)


@router.post("/video/livekit-webhook", include_in_schema=False)
async def livekit_webhook(
    request: Request,
    session: SessionDep,
    provider: VideoDep,
    authorization: str = Header(default=""),
) -> dict[str, bool]:
    """LiveKit egress events. Signed by LiveKit (JWT over the body hash); unsigned = 401."""
    if not recordings.active():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    body = await request.body()
    if not provider.verify_webhook(body, authorization):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid signature")
    try:
        payload: dict[str, Any] = json.loads(body)
    except ValueError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid body") from None
    kind = str(payload.get("event", ""))
    info = payload.get("egressInfo") or payload.get("egress_info")
    if kind.startswith("egress_") and isinstance(info, dict):
        return {"matched": await recordings.apply_egress(session, parse_egress(info))}
    if kind == "room_finished":
        room = payload.get("room") or {}
        if isinstance(room, dict) and room.get("name"):
            await recordings.stop_for_room(session, provider, str(room["name"]))
    return {"matched": False}
