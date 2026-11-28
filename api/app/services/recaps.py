"""Session recaps: a short "what we covered / what to do next" note for each tutoring task.

The LLM provider drafts it from the task description and the session chat when the session
ends or the work is delivered (or when the tutor asks). Only the hired tutor sees the draft and
can edit it; once shared, the student (and a linked guardian) can read it and it no longer
changes. Drafting costs a model call, so it is capped per task and per tutor per day, and every
call is logged in `ai_usage` like the study assistant's.
"""

import logging
import time
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import CurrentUser
from app.core.errors import Forbidden, InvalidState, ProviderError, TooMany
from app.models.entities import AiUsage, Conversation, Message, SessionRecap, Task
from app.observability.logging import event, request_id_var
from app.providers.llm import ChatTurn, LLMError, LLMProvider
from app.schemas.api import RecapOut

log = logging.getLogger("recaps")

# A recap can be drafted while the session is paid (e.g. after the call ends) and afterwards.
WRITABLE = {"paid", "delivered", "completed"}
# Who can read a shared recap: these plus disputed/refunded (kept as a record).
READABLE = WRITABLE | {"disputed", "refunded"}
MAX_GENERATIONS_PER_TASK = 5
RECAPS_PER_DAY = 40
MAX_CHAT_MESSAGES = 60
MAX_CHARS = 2000

RECAP_SYSTEM = (
    "SESSION RECAP. You write a short recap of a tutoring session for the student and their "
    "parent. Use only what the session notes show; do not invent details. Answer in exactly two "
    "parts, each starting on its own line with its label: 'Topics:' (the concepts covered, a "
    "few short bullet lines starting with '- ') and 'Next steps:' (two or three concrete things "
    "the student should practise next, bullet lines starting with '- '). Plain, warm wording."
)


def out(recap: SessionRecap, can_edit: bool = False) -> RecapOut:
    return RecapOut(
        topics=recap.topics,
        next_steps=recap.next_steps,
        status=recap.status,
        generated_by=recap.generated_by,
        updated_at=recap.updated_at,
        shared_at=recap.shared_at,
        can_edit=can_edit,
    )


def parse(textout: str) -> tuple[str, str]:
    """Split the model's answer into (topics, next steps). Anything unlabelled is topics."""
    topics: list[str] = []
    steps: list[str] = []
    current = topics
    for raw in textout.splitlines():
        line = raw.strip()
        low = line.lower()
        if low.startswith("topics:"):
            current, line = topics, line[len("topics:") :].strip()
        elif low.startswith("next steps:"):
            current, line = steps, line[len("next steps:") :].strip()
        if line:
            current.append(line)
    return "\n".join(topics)[:MAX_CHARS].strip(), "\n".join(steps)[:MAX_CHARS].strip()


async def _chat_lines(session: AsyncSession, task: Task) -> list[str]:
    conv = await session.scalar(select(Conversation.id).where(Conversation.task_id == task.id))
    if conv is None:
        return []
    rows = (
        await session.execute(
            select(Message.sender_id, Message.body)
            .where(Message.conversation_id == conv)
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(MAX_CHAT_MESSAGES)
        )
    ).all()
    who = {task.student_id: "Student", task.hired_tutor_id: "Tutor"}
    return [f"{who.get(s, 'Someone')}: {b[:500]}" for s, b in reversed(rows)]


def can_edit(user: CurrentUser, task: Task, recap: SessionRecap | None) -> bool:
    return (
        user.id == task.hired_tutor_id
        and task.status in WRITABLE
        and (recap is None or recap.status == "draft")
    )


def _require_editor(user: CurrentUser, task: Task, recap: SessionRecap | None) -> None:
    if task.hired_tutor_id is None or user.id != task.hired_tutor_id:
        raise Forbidden("only the hired tutor can write the session recap")
    if task.status not in WRITABLE:
        raise InvalidState("a recap can be written once the session is paid")
    if recap is not None and recap.status == "shared":
        raise InvalidState("this recap has already been shared")


async def _check_daily(session: AsyncSession, user_id: object) -> None:
    since = datetime.now(UTC) - timedelta(days=1)
    used = await session.scalar(
        select(func.count())
        .select_from(AiUsage)
        .where(
            AiUsage.user_id == user_id,
            AiUsage.chat_id.is_(None),
            AiUsage.status == "ok",
            AiUsage.created_at >= since,
        )
    )
    if (used or 0) >= RECAPS_PER_DAY:
        raise TooMany("you've drafted a lot of recaps today — try again tomorrow")


async def generate(
    session: AsyncSession, llm: LLMProvider, user: CurrentUser, task: Task
) -> SessionRecap:
    """Draft (or redraft) the recap with the LLM. `task` must already be row-locked."""
    # Serialize this tutor's drafts so parallel requests can't slip past the caps.
    await session.execute(
        text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"recap:{user.id}"}
    )
    recap = await session.get(SessionRecap, task.id, with_for_update=True)
    _require_editor(user, task, recap)
    if recap is not None and recap.generations >= MAX_GENERATIONS_PER_TASK:
        raise TooMany("this recap has been drafted the most times allowed — edit it by hand")
    await _check_daily(session, user.id)

    notes = [f"Task: {task.title}", f"Subject: {task.subject}", f"Request: {task.description}"]
    if task.delivery_note:
        notes.append(f"Tutor's delivery note: {task.delivery_note}")
    chat = await _chat_lines(session, task)
    if chat:
        notes += ["", "Session chat:", *chat]
    start = time.perf_counter()
    try:
        result = await llm.generate(
            system=RECAP_SYSTEM,
            turns=[ChatTurn(role="user", content="\n".join(notes))],
            max_tokens=500,
        )
    except LLMError as exc:
        session.add(_usage(llm.name, "-", "error", user, start))
        await session.commit()
        event(log, "recap.failed", logging.WARNING, provider=llm.name, error=str(exc))
        raise ProviderError(
            "We couldn't draft the recap just now. Please try again in a few minutes."
        ) from exc
    topics, steps = parse(result.text)
    usage = _usage(llm.name, result.model, "ok", user, start)
    usage.input_tokens, usage.output_tokens = result.input_tokens, result.output_tokens
    session.add(usage)
    now = datetime.now(UTC)
    if recap is None:
        recap = SessionRecap(task_id=task.id, generations=0, created_at=now)
        session.add(recap)
    recap.topics, recap.next_steps = topics or "-", steps or "-"
    recap.generated_by, recap.generations = result.model, recap.generations + 1
    recap.status, recap.updated_by, recap.updated_at = "draft", user.id, now
    await session.commit()
    return recap


def _usage(provider: str, model: str, status: str, user: CurrentUser, start: float) -> AiUsage:
    return AiUsage(
        user_id=user.id,
        chat_id=None,  # recaps: no assistant chat
        provider=provider,
        model=model,
        status=status,
        latency_ms=round((time.perf_counter() - start) * 1000),
        premium=False,
        request_id=request_id_var.get(),
    )


async def draft_if_missing(
    session: AsyncSession, llm: LLMProvider, user: CurrentUser, task: Task
) -> None:
    """Best effort after delivery or the end of a call: never fails the action that called it."""
    if user.id != task.hired_tutor_id or task.status not in WRITABLE:
        return
    if await session.get(SessionRecap, task.id) is not None:
        return
    try:
        locked = await session.get(Task, task.id, with_for_update=True)
        if locked is not None:
            await generate(session, llm, user, locked)
    except (ProviderError, TooMany, InvalidState, Forbidden) as exc:
        await session.rollback()
        event(log, "recap.auto_skipped", logging.INFO, reason=type(exc).__name__)


async def save(
    session: AsyncSession, user: CurrentUser, task: Task, topics: str, steps: str, share: bool
) -> SessionRecap:
    recap = await session.get(SessionRecap, task.id, with_for_update=True)
    _require_editor(user, task, recap)
    now = datetime.now(UTC)
    if recap is None:
        recap = SessionRecap(task_id=task.id, generations=0, generated_by="", created_at=now)
        session.add(recap)
    recap.topics, recap.next_steps = topics, steps
    recap.updated_by, recap.updated_at = user.id, now
    recap.status = "draft"
    if share:
        recap.status, recap.shared_at = "shared", now
    await session.commit()
    return recap


async def visible(session: AsyncSession, user: CurrentUser, task: Task) -> RecapOut | None:
    """The recap as this task party may see it: the tutor sees drafts, everyone else only
    a shared recap."""
    recap = await session.get(SessionRecap, task.id)
    if recap is None:
        return None
    if recap.status == "shared" and task.status in READABLE:
        return out(recap, can_edit(user, task, recap))
    if user.id == task.hired_tutor_id:
        return out(recap, can_edit(user, task, recap))
    return None
