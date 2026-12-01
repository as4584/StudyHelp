import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.dependencies import SessionDep, UserDep
from app.core.config import get_settings
from app.core.errors import VideoDisabled
from app.models.entities import Task
from app.providers.llm import LLMProvider, get_llm_provider
from app.providers.video import VideoProvider, get_video_provider
from app.schemas.api import VideoJoinOut, VideoStatusOut
from app.services import recaps, video


def _enabled() -> None:
    if not get_settings().video_enabled:
        raise VideoDisabled("video sessions are not enabled")


router = APIRouter(prefix="/tasks", tags=["video"], dependencies=[Depends(_enabled)])
VideoDep = Annotated[VideoProvider, Depends(get_video_provider)]
LLMDep = Annotated[LLMProvider, Depends(get_llm_provider)]


@router.post("/{task_id}/video/join", response_model=VideoJoinOut)
async def join_video(
    task_id: uuid.UUID, user: UserDep, session: SessionDep, provider: VideoDep
) -> VideoJoinOut:
    j = await video.join(session, provider, user, task_id)
    return VideoJoinOut(
        url=j.url,
        token=j.token,
        expires_at=j.expires_at,
        room=j.room,
        identity=j.identity,
        recording=j.recording,
    )


@router.get("/{task_id}/video", response_model=VideoStatusOut)
async def video_status(task_id: uuid.UUID, user: UserDep, session: SessionDep) -> VideoStatusOut:
    st = await video.status(session, user, task_id)
    return VideoStatusOut(
        status=st.status,
        joinable=st.joinable,
        recording_notice=st.recording_notice,
        notice_acknowledged=st.notice_acknowledged,
        recording=st.recording,
    )


@router.post("/{task_id}/video/recording-notice", status_code=204)
async def acknowledge_recording_notice(
    task_id: uuid.UUID, user: UserDep, session: SessionDep
) -> None:
    """The participant read "This session is recorded for safety and dispute resolution" and
    agreed. Logged with their user id and the time; required before joining a recorded call."""
    await video.acknowledge_recording(session, user, task_id)


@router.post("/{task_id}/video/end", response_model=VideoStatusOut)
async def end_video(
    task_id: uuid.UUID, user: UserDep, session: SessionDep, provider: VideoDep, llm: LLMDep
) -> VideoStatusOut:
    await video.end(session, provider, user, task_id)
    # When the tutor ends the call, draft the session recap for them to check (best effort).
    task = await session.get(Task, task_id)
    if task is not None:
        await recaps.draft_if_missing(session, llm, user, task)
    return VideoStatusOut(status="ended", joinable=False)
