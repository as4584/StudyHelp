"""Shared whiteboard for a tutoring session: only the student and the hired tutor.

Live strokes travel over the LiveKit data channel while both are in the call; this stores the
scene so it survives reloads and works outside a call. Writes are optimistic: each PUT names
the version it was based on and gets 409 (with the current scene) if the other person saved
first, so neither side silently overwrites the other.
"""

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.api.dependencies import CurrentUser, SessionDep, UserDep
from app.core.errors import Forbidden, InvalidState
from app.core.limits import WHITEBOARD_MAX_BYTES
from app.models.entities import Task, TaskWhiteboard
from app.schemas.api import WhiteboardIn, WhiteboardOut
from app.services import marketplace

router = APIRouter(prefix="/tasks", tags=["whiteboard"])

# Inside a paid session; the board stays available after delivery and completion.
OPEN = {"paid", "delivered", "completed", "disputed"}
# While a dispute is reviewed the board is evidence: both people can see it, nobody edits it.
FROZEN = {"disputed"}


async def _task(session: SessionDep, user: CurrentUser, task_id: uuid.UUID, lock: bool) -> Task:
    task = await marketplace.get_visible_task(session, user, task_id, for_update=lock)
    if task.hired_tutor_id is None or user.id not in (task.student_id, task.hired_tutor_id):
        raise Forbidden("only the student and the hired tutor can use this whiteboard")
    if task.status not in OPEN:
        raise InvalidState("the whiteboard opens once the session is paid")
    return task


# Element types that load another site inside the board (and run it in the other person's
# browser); element `link`s are clickable URLs. Neither belongs on a tutoring whiteboard.
BLOCKED_TYPES = {"embeddable", "iframe"}


def safe_scene(scene: dict[str, Any]) -> dict[str, Any]:
    """Drop embeddable/iframe elements and every element's `link`, whatever the client sent."""
    elements = scene.get("elements")
    if not isinstance(elements, list):
        return scene
    kept = [
        {k: v for k, v in el.items() if k != "link"} if isinstance(el, dict) else el
        for el in elements
        if not (isinstance(el, dict) and el.get("type") in BLOCKED_TYPES)
    ]
    return {**scene, "elements": kept}


def _out(wb: TaskWhiteboard | None, read_only: bool = False) -> WhiteboardOut:
    if wb is None:
        return WhiteboardOut(scene=None, version=0, updated_at=None, read_only=read_only)
    return WhiteboardOut(
        scene=wb.scene, version=wb.version, updated_at=wb.updated_at, read_only=read_only
    )


@router.get("/{task_id}/whiteboard", response_model=WhiteboardOut)
async def get_whiteboard(
    task_id: uuid.UUID, user: UserDep, session: SessionDep, since: int | None = None
) -> WhiteboardOut:
    """`since`: the version the caller already has. If nothing is newer the scene is left out,
    so the open board can check for the other side's changes often without re-downloading
    every image each time."""
    task = await _task(session, user, task_id, lock=False)
    wb = await session.get(TaskWhiteboard, task.id)
    read_only = task.status in FROZEN
    if wb is not None and since is not None and wb.version <= since:
        return WhiteboardOut(
            scene=None, version=wb.version, updated_at=wb.updated_at, read_only=read_only
        )
    return _out(wb, read_only)


@router.put(
    "/{task_id}/whiteboard",
    response_model=WhiteboardOut,
    responses={409: {"model": WhiteboardOut}, 413: {}},
)
async def put_whiteboard(
    task_id: uuid.UUID, body: WhiteboardIn, user: UserDep, session: SessionDep
) -> WhiteboardOut | JSONResponse:
    # The request body is already capped by BodyLimitMiddleware; this guards the stored scene.
    # Measure UTF-8 bytes: the default ASCII escaping would count Hindi or emoji text 2-6x.
    body.scene = safe_scene(body.scene)
    size = len(json.dumps(body.scene, separators=(",", ":"), ensure_ascii=False).encode())
    if size > WHITEBOARD_MAX_BYTES:
        return JSONResponse(
            {"detail": "whiteboard is too large", "code": "too_large"}, status_code=413
        )
    # The task row lock serializes concurrent saves, including the very first one.
    task = await _task(session, user, task_id, lock=True)
    if task.status in FROZEN:
        raise InvalidState("the whiteboard is frozen while the dispute is reviewed")
    stmt = select(TaskWhiteboard).where(TaskWhiteboard.task_id == task.id)
    wb = (await session.execute(stmt)).scalar_one_or_none()
    current = wb.version if wb else 0
    if body.base_version != current:
        return JSONResponse(
            _out(wb).model_dump(mode="json") | {"code": "version_conflict"}, status_code=409
        )
    now = datetime.now(UTC)
    if wb is None:
        wb = TaskWhiteboard(
            task_id=task.id, scene=body.scene, version=1, updated_by=user.id, updated_at=now
        )
        session.add(wb)
    else:
        wb.scene, wb.version, wb.updated_by, wb.updated_at = (
            body.scene,
            wb.version + 1,
            user.id,
            now,
        )
    await session.commit()
    return _out(wb)
