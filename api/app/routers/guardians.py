"""Guardian links. Students invite and revoke; guardians accept and then read only."""

import uuid

from fastapi import APIRouter

from app.api.dependencies import GuardianDep, SessionDep, StudentDep
from app.schemas.api import (
    GuardianChildOut,
    GuardianConsentRequestOut,
    GuardianInviteIn,
    GuardianInviteOut,
    GuardianLinkOut,
    GuardianSessionOut,
)
from app.services import guardians, policies

router = APIRouter(tags=["guardians"])


# ---- the student's side


@router.get("/me/guardians", response_model=list[GuardianLinkOut])
async def my_guardians(student: StudentDep, session: SessionDep) -> list[GuardianLinkOut]:
    return [GuardianLinkOut.model_validate(g) for g in await guardians.links(session, student)]


@router.post("/me/guardians", response_model=GuardianLinkOut, status_code=201)
async def invite_guardian(
    body: GuardianInviteIn, student: StudentDep, session: SessionDep
) -> GuardianLinkOut:
    return GuardianLinkOut.model_validate(await guardians.invite(session, student, body.email))


@router.delete("/me/guardians/{link_id}", status_code=204)
async def revoke_guardian(link_id: uuid.UUID, student: StudentDep, session: SessionDep) -> None:
    await guardians.revoke(session, student, link_id)


# ---- the guardian's side (read-only, apart from accepting an invite)


@router.get("/guardian/invites", response_model=list[GuardianInviteOut])
async def my_invites(guardian: GuardianDep, session: SessionDep) -> list[GuardianInviteOut]:
    return await guardians.pending_invites(session, guardian)


@router.post("/guardian/invites/{link_id}/accept", status_code=204)
async def accept_invite(link_id: uuid.UUID, guardian: GuardianDep, session: SessionDep) -> None:
    await guardians.accept(session, guardian, link_id)


@router.get("/guardian/consents", response_model=list[GuardianConsentRequestOut])
async def consent_requests(
    guardian: GuardianDep, session: SessionDep
) -> list[GuardianConsentRequestOut]:
    """Students under 18 asking this guardian (by their signed-in email) to approve."""
    return await policies.consent_requests(session, guardian)


@router.post("/guardian/consents/{student_id}/approve", status_code=204)
async def approve_consent(
    student_id: uuid.UUID, guardian: GuardianDep, session: SessionDep
) -> None:
    await policies.decide_consent(session, guardian, student_id, approve=True)
    await session.commit()


@router.post("/guardian/consents/{student_id}/decline", status_code=204)
async def decline_consent(
    student_id: uuid.UUID, guardian: GuardianDep, session: SessionDep
) -> None:
    await policies.decide_consent(session, guardian, student_id, approve=False)
    await session.commit()


@router.get("/guardian/children", response_model=list[GuardianChildOut])
async def my_children(guardian: GuardianDep, session: SessionDep) -> list[GuardianChildOut]:
    return await guardians.children(session, guardian)


@router.get("/guardian/children/{student_id}/sessions", response_model=list[GuardianSessionOut])
async def child_sessions(
    student_id: uuid.UUID, guardian: GuardianDep, session: SessionDep
) -> list[GuardianSessionOut]:
    return await guardians.sessions(session, guardian, student_id)
