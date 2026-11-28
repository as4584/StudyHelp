"""Session recap for a task: the hired tutor drafts, edits and shares it; the student reads it
once shared. Guardians read shared recaps through /guardian routes only."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.dependencies import SessionDep, TutorDep, UserDep
from app.core.errors import NotFound
from app.providers.llm import LLMProvider, get_llm_provider
from app.schemas.api import RecapIn, RecapOut
from app.services import marketplace, recaps

router = APIRouter(prefix="/tasks", tags=["recaps"])
LLMDep = Annotated[LLMProvider, Depends(get_llm_provider)]


@router.get("/{task_id}/recap", response_model=RecapOut | None)
async def get_recap(task_id: uuid.UUID, user: UserDep, session: SessionDep) -> RecapOut | None:
    task = await marketplace.get_visible_task(session, user, task_id)
    if user.id not in (task.student_id, task.hired_tutor_id) and user.role != "admin":
        raise NotFound("task not found")  # e.g. a tutor browsing an open request
    return await recaps.visible(session, user, task)


@router.post("/{task_id}/recap/generate", response_model=RecapOut)
async def generate_recap(
    task_id: uuid.UUID, tutor: TutorDep, session: SessionDep, llm: LLMDep
) -> RecapOut:
    task = await marketplace.get_visible_task(session, tutor, task_id, for_update=True)
    recap = await recaps.generate(session, llm, tutor, task)
    return recaps.out(recap, recaps.can_edit(tutor, task, recap))


@router.put("/{task_id}/recap", response_model=RecapOut)
async def save_recap(
    task_id: uuid.UUID, body: RecapIn, tutor: TutorDep, session: SessionDep
) -> RecapOut:
    task = await marketplace.get_visible_task(session, tutor, task_id, for_update=True)
    recap = await recaps.save(session, tutor, task, body.topics, body.next_steps, body.share)
    return recaps.out(recap, recaps.can_edit(tutor, task, recap))
