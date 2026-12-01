import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import exists, func, select
from sqlalchemy.exc import IntegrityError

from app.api.dependencies import ClaimsDep, CurrentUser, SessionDep, TutorDep, UserDep
from app.core.errors import DomainError
from app.models.entities import Profile, TutorProfile
from app.providers.storage import StorageProvider, get_storage
from app.routers.avatars import avatar_link, avatar_version
from app.schemas.api import (
    LANG_PATTERN,
    GuardianConsentIn,
    MeOut,
    OnboardIn,
    PolicyAcceptIn,
    ProfileOut,
    ProfilePatch,
    PublicReviewOut,
    PublicTutorOut,
    TutorApplicationIn,
    TutorOut,
)
from app.services import account, bot_check, guardians, policies, reviews
from app.services.audit import audit
from app.services.payments import is_premium

router = APIRouter(tags=["profile"])


async def _invite_consenting_guardian(session: SessionDep, user: CurrentUser) -> None:
    """The guardian named for a minor is also invited to follow their sessions (read-only).
    No separate email: the consent request already asks them to sign in."""
    p = user.profile
    if p.role == "student" and p.guardian_email and (await policies.status(session, p)).minor:
        try:
            await guardians.invite(session, user, p.guardian_email, send=False)
        except DomainError:  # e.g. the invite limit: consent itself already succeeded
            await session.rollback()
            await session.refresh(p)  # rollback expired it; _me reads it next


async def _me(session: SessionDep, profile: Profile) -> MeOut:
    tutor = await session.get(TutorProfile, profile.id)
    return MeOut(
        profile=ProfileOut.model_validate(profile),
        tutor=TutorOut.model_validate(tutor) if tutor else None,
        premium=await is_premium(session, profile.id),
        policy=await policies.status(session, profile),
    )


@router.get("/me", response_model=MeOut)
async def get_me(user: UserDep, session: SessionDep) -> MeOut:
    return await _me(session, user.profile)


@router.post("/me/onboard", response_model=MeOut, status_code=201)
async def onboard(body: OnboardIn, claims: ClaimsDep, session: SessionDep) -> MeOut:
    """Create the caller's profile, together with their policy acceptance. The id always comes
    from the verified token. A bot check token is required: no profile, no use of the app."""
    import uuid

    # No remoteip: behind Vercel/Cloudflare the first X-Forwarded-For entry is whatever the
    # client typed, and Turnstile works without it.
    await bot_check.verify(body.bot_token)

    profile = Profile(
        id=uuid.UUID(claims.sub),
        role=body.role,
        display_name=body.display_name,
        preferred_language=body.preferred_language,
    )
    session.add(profile)
    try:
        await session.flush()
        if body.policy is not None and body.role != "guardian":
            await policies.accept(session, profile, claims.email, body.policy)
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Profile already exists") from exc
    return await _me(session, profile)


@router.post("/me/policy", response_model=MeOut)
async def accept_policy(body: PolicyAcceptIn, user: UserDep, session: SessionDep) -> MeOut:
    """Accept the current policy version later: existing accounts, new versions, or a parent's
    consent for a student under 18."""
    await policies.accept(session, user.profile, user.email, body)
    await session.commit()
    await _invite_consenting_guardian(session, user)
    return await _me(session, user.profile)


@router.post("/me/policy/guardian", response_model=MeOut)
async def guardian_consent(body: GuardianConsentIn, user: UserDep, session: SessionDep) -> MeOut:
    """A student under 18 names their parent/guardian after sign-up. This only asks: consent
    counts once the guardian approves it from their own account (POST /guardian/consents/...)."""
    await policies.guardian_consent(session, user.profile, user.email, body)
    await session.commit()
    await _invite_consenting_guardian(session, user)
    return await _me(session, user.profile)


@router.post("/me/policy/guardian/resend", response_model=MeOut)
async def resend_guardian_request(user: UserDep, session: SessionDep) -> MeOut:
    """Email the parent/guardian again asking them to approve (at most once an hour)."""
    await policies.resend_request(session, user.profile)
    await session.commit()
    return await _me(session, user.profile)


@router.patch("/me", response_model=MeOut)
async def patch_me(body: ProfilePatch, user: UserDep, session: SessionDep) -> MeOut:
    profile = user.profile
    if body.display_name is not None:
        profile.display_name = body.display_name
    if body.preferred_language is not None:
        profile.preferred_language = body.preferred_language
    if body.avatar_url is not None:
        profile.avatar_url = body.avatar_url or None
    if body.time_zone is not None:
        profile.time_zone = body.time_zone or None
    await session.commit()
    return await _me(session, profile)


@router.get("/me/export")
async def export_me(user: UserDep, session: SessionDep) -> Response:
    """Everything StudyHelp holds about the caller, as a JSON download. Only their own records,
    and only the parts of shared records (chats) that they wrote themselves."""
    import json

    data = await account.export(session, user)
    return Response(
        json.dumps(data, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={
            "Content-Disposition": 'attachment; filename="studyhelp-my-data.json"',
            "Cache-Control": "no-store",
        },
    )


@router.delete("/me", status_code=204)
async def delete_me(
    user: UserDep,
    claims: ClaimsDep,
    session: SessionDep,
    storage: Annotated[StorageProvider, Depends(get_storage)],
) -> Response:
    """Delete the caller's account. Needs a fresh sign-in; refused while a session or a held
    payment is in progress, and for the last admin. Ledgers and audit logs are kept."""
    await account.delete_account(session, storage, user, claims.raw)
    return Response(status_code=204)


@router.put("/tutors/me/application", response_model=TutorOut)
async def submit_application(
    body: TutorApplicationIn, tutor: TutorDep, session: SessionDep
) -> TutorOut:
    tp = await session.get(TutorProfile, tutor.id, with_for_update=True)
    if tp is None:
        tp = TutorProfile(
            user_id=tutor.id,
            status="pending",
            payouts_enabled=False,
            rating_avg=0,
            rating_count=0,
            **body.model_dump(exclude={"main_subject"}),
        )
        session.add(tp)
    else:
        # Adding a subject or level (not dropping one) needs vetting.
        teaches_new = not (
            set(body.subjects) <= set(tp.subjects) and set(body.levels) <= set(tp.levels)
        )
        tp.bio, tp.subjects, tp.hourly_rate_cents = body.bio, body.subjects, body.hourly_rate_cents
        tp.years_experience = body.years_experience
        tp.levels = list(body.levels)
        if tp.status == "rejected" or (tp.status == "approved" and teaches_new):
            # Editing a rejected application resubmits it; an approved tutor who changes their
            # subjects or levels (e.g. adds high school) is vetted again before teaching them.
            tp.status = "pending"
    audit(
        session,
        actor=tutor.id,
        action="tutor.application_submitted",
        entity_type="tutor_profile",
        entity_id=tutor.id,
    )
    await session.commit()
    return TutorOut.model_validate(tp)


TutorSort = Literal["recommended", "price_low", "price_high", "experience", "newest"]


@router.get("/tutors", response_model=list[PublicTutorOut])
async def list_tutors(
    session: SessionDep,
    _: UserDep,
    request: Request,
    subject: str | None = None,
    language: Annotated[str | None, Query(pattern=LANG_PATTERN)] = None,
    min_rate_cents: Annotated[int | None, Query(ge=0)] = None,
    max_rate_cents: Annotated[int | None, Query(ge=0)] = None,
    q: Annotated[str | None, Query(max_length=80)] = None,
    sort: TutorSort = "recommended",
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[PublicTutorOut]:
    """Browse approved, active tutors with filters. Every order ends on user_id so pages
    never repeat or skip a tutor. "recommended" ranks by rating today; when reviews grow
    richer it is the one place to change the ranking."""
    order = {
        "recommended": (TutorProfile.rating_avg.desc(), TutorProfile.rating_count.desc()),
        "price_low": (TutorProfile.hourly_rate_cents.asc(),),
        "price_high": (TutorProfile.hourly_rate_cents.desc(),),
        "experience": (TutorProfile.years_experience.desc().nulls_last(),),
        "newest": (TutorProfile.created_at.desc(),),
    }[sort]
    stmt = (
        select(TutorProfile, Profile.display_name, Profile.preferred_language, avatar_version)
        .join(Profile, Profile.id == TutorProfile.user_id)
        .where(TutorProfile.status == "approved", Profile.is_active)
        .order_by(*order, TutorProfile.user_id)
        .limit(limit)
        .offset(offset)
    )
    if language:
        stmt = stmt.where(Profile.preferred_language == language)
    if min_rate_cents is not None:
        stmt = stmt.where(TutorProfile.hourly_rate_cents >= min_rate_cents)
    if max_rate_cents is not None:
        stmt = stmt.where(TutorProfile.hourly_rate_cents <= max_rate_cents)
    if q and q.strip():
        # Plain substring match on the name; % and _ are escaped so they match literally.
        needle = q.strip().lower()
        for ch in ("\\", "%", "_"):
            needle = needle.replace(ch, "\\" + ch)
        stmt = stmt.where(func.lower(Profile.display_name).like(f"%{needle}%", escape="\\"))
    if subject and subject.strip():
        # Case-insensitive: "math" finds a tutor who listed "Math".
        listed = func.unnest(TutorProfile.subjects).table_valued("s").render_derived()
        stmt = stmt.where(
            exists(
                select(1)
                .select_from(listed)
                .where(func.lower(listed.c.s) == subject.strip().lower())
            )
        )
    rows = (await session.execute(stmt)).all()
    badges = await reviews.badges_for(session, {r[0].user_id for r in rows})
    return [
        PublicTutorOut.model_validate(
            {
                **TutorOut.model_validate(tp).model_dump(),
                "display_name": n,
                "avatar_url": avatar_link(request, tp.user_id, av),
                "badges": badges[tp.user_id],
                "languages": [lang],
            }
        )
        for tp, n, lang, av in rows
    ]


@router.get("/tutors/{tutor_id}/reviews", response_model=list[PublicReviewOut])
async def tutor_reviews(
    tutor_id: uuid.UUID,
    session: SessionDep,
    _: UserDep,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> list[PublicReviewOut]:
    """Recent visible reviews of an approved tutor (hidden reviews never appear)."""
    tp = await session.get(TutorProfile, tutor_id)
    if tp is None or tp.status != "approved":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "tutor not found")
    revs = await reviews.recent(session, tutor_id, limit)
    names = dict(
        (
            await session.execute(
                select(Profile.id, Profile.display_name).where(
                    Profile.id.in_({r.student_id for r in revs})
                )
            )
        ).all()
    )
    return [
        PublicReviewOut.model_validate(r).model_copy(
            update={"student_first_name": (names.get(r.student_id) or "").split(" ")[0]}
        )
        for r in revs
    ]
