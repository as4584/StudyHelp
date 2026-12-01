"""Sign-up policies: acceptance records and the gates that depend on them.

Tutors sign the Tutor Policy and Independent Contractor Agreement (typed full legal name) and
cannot send offers until that signature is on record. Students accept the Student and Parent
Policy; a student under 18 also needs a parent/guardian's consent before booking a session.
That consent counts only once the guardian approves it themselves, signed in to their own account
with the email the student gave (sign-in emails are confirmed, so this proves they own it). What
the student types is only a request: until the guardian approves, the student cannot book.
Gates check the CURRENT policy version, so publishing a new version asks everyone to accept again.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import CurrentUser
from app.core.errors import Forbidden, InvalidState, NotFound
from app.models.entities import GuardianLink, PolicyAcceptance, Profile
from app.schemas.api import (
    GuardianConsentIn,
    GuardianConsentRequestOut,
    PolicyAcceptIn,
    PolicyStatusOut,
)
from app.services import notifications
from app.services.audit import audit

# Bump a version whenever its policy text changes (web/src/content/policies.ts shows the text).
POLICIES = {
    "tutor": ("tutor_agreement", "Tutor Policy and Independent Contractor Agreement"),
    "student": ("student_policy", "Student and Parent Policy and Terms of Use"),
}
VERSIONS = {"tutor_agreement": "draft-2026-11-08", "student_policy": "draft-2026-11-08"}
# How many rules each policy's acknowledgment checklist has (the `rules` arrays in policies.ts).
RULE_COUNTS = {"tutor_agreement": 5, "student_policy": 4}
ADULT_AGE = 18
MIN_STUDENT_AGE = 13  # Student and Parent Policy 1.4
UNDER_13 = f"students must be {MIN_STUDENT_AGE} or older to use StudyHelp"


def age_on(dob: date, today: date) -> int:
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def _today() -> date:
    """The latest calendar date anywhere on Earth (UTC+14). Someone whose birthday has already
    begun where they live is never told they are a year younger than they are."""
    return (datetime.now(UTC) + timedelta(hours=14)).date()


def adult_cutoff(today: date | None = None) -> date:
    """Anyone born AFTER this date is under 18 today."""
    today = today or _today()
    try:
        return today.replace(year=today.year - ADULT_AGE)
    except ValueError:  # 29 February
        return today.replace(year=today.year - ADULT_AGE, day=28)


def is_minor(profile: Profile) -> bool:
    dob = profile.date_of_birth
    return dob is not None and age_on(dob, _today()) < ADULT_AGE


def awaits_consent(profile: Profile) -> bool:
    """A student under 18 whose guardian has not (yet) verifiably approved."""
    return profile.role == "student" and is_minor(profile) and consent_state(profile) != "verified"


def may_be_tutored() -> Any:
    """SQL condition on Profile: not a student awaiting guardian consent (see awaits_consent)."""
    return or_(
        Profile.date_of_birth.is_(None),
        Profile.date_of_birth <= adult_cutoff(),
        and_(
            Profile.guardian_consent_status == "verified",
            Profile.guardian_consent_version == VERSIONS["student_policy"],
        ),
    )


def _same_email(a: str | None, b: str | None) -> bool:
    return bool(a) and bool(b) and a.strip().lower() == b.strip().lower()  # type: ignore[union-attr]


def _set_guardian(profile: Profile, email: str | None, name: str, mail: str) -> None:
    if _same_email(mail, email):
        raise InvalidState("the parent or guardian's email must be their own, not the student's")
    profile.guardian_name, profile.guardian_email = name, mail


def consent_state(profile: Profile) -> str:
    """none | pending | verified | declined. Only the guardian's own approval of the CURRENT
    student policy is "verified"; consent recorded before verification existed is "pending"."""
    if (
        profile.guardian_consent_status == "verified"
        and profile.guardian_consent_version == VERSIONS["student_policy"]
    ):
        return "verified"
    if profile.guardian_consent_status == "declined":
        return "declined"
    return "pending" if profile.guardian_email else "none"


async def _send_request(session: AsyncSession, profile: Profile, key: str) -> bool:
    """Email the guardian asking them to sign in and approve. One per `key`."""
    mail = (profile.guardian_email or "").strip().lower()
    return await notifications.notify_address(
        session,
        to_email=mail,
        kind="guardian_consent_request",
        dedupe_key=f"guardian_consent:{profile.id}:{mail}:{key}",
        params=notifications.params(name=profile.display_name, email=mail),
        link_path="/guardian",
        lang=profile.preferred_language,
        quota_student=profile.id,
    )


async def _request_guardian(
    session: AsyncSession, profile: Profile, email: str | None, name: str, mail: str
) -> None:
    """The student names their guardian: a PENDING request, never consent. Once the guardian
    has approved, their details are fixed."""
    if consent_state(profile) == "verified":
        return
    changed = not _same_email(mail, profile.guardian_email)
    _set_guardian(profile, email, name, mail)
    if changed or profile.guardian_consent_status != "pending":
        profile.guardian_consent_status = "pending"
        profile.guardian_consent_version = None
        profile.guardian_consent_decided_at = None
        profile.guardian_consent_decided_by = None
    await _send_request(session, profile, "first")


async def _accepted_by(session: AsyncSession, user_id: uuid.UUID, policy: str) -> dict[str, str]:
    """Who accepted the current version of `policy` for this user: {"user"|"guardian": name}."""
    rows = await session.execute(
        select(PolicyAcceptance.accepted_by, PolicyAcceptance.full_name).where(
            PolicyAcceptance.user_id == user_id,
            PolicyAcceptance.policy == policy,
            PolicyAcceptance.policy_version == VERSIONS[policy],
        )
    )
    return {by: name for by, name in rows.all()}


async def status(session: AsyncSession, profile: Profile) -> PolicyStatusOut:
    if profile.role not in POLICIES:
        return PolicyStatusOut(ready=True)
    policy, title = POLICIES[profile.role]
    by = await _accepted_by(session, profile.id, policy)
    dob = profile.date_of_birth
    minor = dob is not None and age_on(dob, _today()) < ADULT_AGE
    accepted = "user" in by and (profile.role == "tutor" or dob is not None)
    state = consent_state(profile) if profile.role == "student" else "none"
    guardian = state == "verified"
    return PolicyStatusOut(
        policy=policy,
        title=title,
        version=VERSIONS[policy],
        accepted=accepted,
        accepted_name=by.get("user"),
        date_of_birth=dob,
        minor=minor,
        guardian_name=profile.guardian_name,
        guardian_email=profile.guardian_email,
        guardian_consent=guardian,
        guardian_consent_status=state,
        guardian_consent_at=profile.guardian_consent_decided_at if state != "pending" else None,
        ready=accepted and (not minor or guardian),
    )


async def accept(
    session: AsyncSession, profile: Profile, email: str | None, body: PolicyAcceptIn
) -> None:
    """Record acceptance of the caller's policy (and guardian consent, if given). Idempotent."""
    if profile.role not in POLICIES:
        raise InvalidState("this account has no sign-up policy to accept")
    if profile.age_check_failed_at is not None:
        raise Forbidden(UNDER_13)
    policy, _ = POLICIES[profile.role]
    if len(body.rules) != RULE_COUNTS[policy] or not all(body.rules):
        raise InvalidState("check each rule to show you understand it")
    rows = [("user", body.full_name, email or "")]
    if profile.role == "student":
        dob = profile.date_of_birth or body.date_of_birth
        if dob is None:
            raise InvalidState("date of birth is required")
        today = _today()
        if dob > today or age_on(dob, today) > 120:
            raise InvalidState("enter a real date of birth")
        if age_on(dob, today) < MIN_STUDENT_AGE:
            # Remembered, so typing an older date next time doesn't get around it.
            profile.age_check_failed_at = datetime.now(UTC)
            await session.commit()
            raise InvalidState(UNDER_13)
        profile.date_of_birth = dob
        if age_on(dob, today) < ADULT_AGE:
            verified = consent_state(profile) == "verified"
            if verified:  # the guardian who approved stays the guardian on record
                name, mail = profile.guardian_name, profile.guardian_email
            else:
                name = body.guardian_name or profile.guardian_name
                mail = body.guardian_email or profile.guardian_email
            if not name or not mail:
                raise InvalidState("students under 18 need a parent or guardian's name and email")
            # What the student typed is kept as evidence of the request; it is not consent.
            rows.append(("guardian", name, mail))
            await _request_guardian(session, profile, email, name, mail)
    for by, name, mail in rows:
        await session.execute(
            insert(PolicyAcceptance)
            .values(
                user_id=profile.id,
                policy=policy,
                policy_version=VERSIONS[policy],
                accepted_by=by,
                full_name=name,
                email=mail,
            )
            .on_conflict_do_nothing()
        )
    audit(
        session,
        actor=profile.id,
        action="policy.accepted",
        entity_type="profile",
        entity_id=profile.id,
        metadata={"policy": policy, "version": VERSIONS[policy], "by": [r[0] for r in rows]},
    )


async def guardian_consent(
    session: AsyncSession, profile: Profile, email: str | None, body: GuardianConsentIn
) -> None:
    """A student under 18 who already accepted the policy names their parent/guardian. This only
    records a PENDING request and emails the guardian, who approves it from their own account.
    Once the guardian has approved, their details are fixed; repeating it changes nothing."""
    s = await status(session, profile)
    if profile.role != "student" or not s.accepted:
        raise InvalidState("accept the Student and Parent Policy first")
    if not s.minor:
        raise InvalidState("parent or guardian consent is only needed for students under 18")
    if s.guardian_consent:
        return
    await _request_guardian(session, profile, email, body.guardian_name, body.guardian_email)
    policy = POLICIES["student"][0]
    await session.execute(
        insert(PolicyAcceptance)
        .values(
            user_id=profile.id,
            policy=policy,
            policy_version=VERSIONS[policy],
            accepted_by="guardian",
            full_name=body.guardian_name,
            email=body.guardian_email,
        )
        .on_conflict_do_nothing()
    )
    audit(
        session,
        actor=profile.id,
        action="policy.accepted",
        entity_type="profile",
        entity_id=profile.id,
        metadata={"policy": policy, "version": VERSIONS[policy], "by": ["guardian"]},
    )


async def resend_request(session: AsyncSession, profile: Profile) -> None:
    """Email the guardian again (at most once an hour)."""
    if profile.role != "student" or consent_state(profile) != "pending":
        raise InvalidState("there is no request waiting for your parent or guardian")
    hour = datetime.now(UTC).strftime("%Y%m%d%H")
    if not await _send_request(session, profile, hour):
        raise InvalidState("we already emailed them in the last hour; please try again later")


# ---- the guardian's side: approve or decline from their own signed-in account


async def consent_requests(
    session: AsyncSession, guardian: CurrentUser
) -> list[GuardianConsentRequestOut]:
    """Requests addressed to the signed-in guardian's (confirmed) email."""
    mail = await notifications.confirmed_email(session, guardian.id)
    if not mail:
        return []
    rows = (
        await session.execute(
            select(Profile)
            .where(
                Profile.role == "student",
                Profile.is_active,
                func.lower(func.trim(Profile.guardian_email)) == mail,
            )
            .order_by(Profile.created_at)
        )
    ).scalars()
    return [
        GuardianConsentRequestOut(
            student_id=p.id,
            student_name=p.display_name,
            guardian_name=p.guardian_name or "",
            status=state,
        )
        for p in rows
        if (state := consent_state(p)) in ("pending", "declined")
    ]


async def decide_consent(
    session: AsyncSession, guardian: CurrentUser, student_id: uuid.UUID, approve: bool
) -> None:
    """The guardian approves (or declines / withdraws) consent. Only a signed-in user whose
    email equals the guardian email on record, and is CONFIRMED, may; anyone else gets 404."""
    mail = await notifications.confirmed_email(session, guardian.id)
    p = await session.get(Profile, student_id, with_for_update=True)
    if (
        p is None
        or p.role != "student"
        or not p.is_active
        or not _same_email(p.guardian_email, mail)
        or consent_state(p) == "none"
    ):
        raise NotFound("consent request not found")
    if approve and consent_state(p) == "verified":
        return
    p.guardian_consent_status = "verified" if approve else "declined"
    p.guardian_consent_version = VERSIONS["student_policy"] if approve else None
    p.guardian_consent_decided_at = datetime.now(UTC)
    p.guardian_consent_decided_by = guardian.id
    if approve:  # approving also lets them follow the student's sessions (read-only)
        await session.execute(
            update(GuardianLink)
            .where(
                GuardianLink.student_id == p.id,
                GuardianLink.status == "pending",
                func.lower(GuardianLink.guardian_email) == mail,
            )
            .values(status="active", guardian_id=guardian.id, accepted_at=func.now())
        )
    audit(
        session,
        actor=guardian.id,
        action="guardian.consent_approved" if approve else "guardian.consent_declined",
        entity_type="profile",
        entity_id=p.id,
        metadata={"version": VERSIONS["student_policy"]},
    )


async def require_tutor_signed(session: AsyncSession, tutor_id: uuid.UUID) -> None:
    if "user" not in await _accepted_by(session, tutor_id, "tutor_agreement"):
        raise Forbidden("sign the Tutor Policy and Contractor Agreement before sending offers")


async def tutor_signed(session: AsyncSession, tutor_id: uuid.UUID) -> bool:
    return "user" in await _accepted_by(session, tutor_id, "tutor_agreement")


async def require_can_book(session: AsyncSession, student: Profile) -> None:
    s = await status(session, student)
    if not s.accepted:
        raise Forbidden("accept the Student and Parent Policy before booking a session")
    if not s.ready:
        raise Forbidden(
            "a parent or guardian must approve from their own account before booking a session"
        )
