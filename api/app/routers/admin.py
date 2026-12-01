import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from app.api.dependencies import AdminDep, SessionDep
from app.core.config import get_settings
from app.models.entities import (
    AuditLog,
    Dispute,
    Payment,
    PolicyAcceptance,
    Profile,
    Review,
    TutorProfile,
)
from app.providers.payments import get_gateway
from app.providers.payments.base import PaymentGateway
from app.schemas.api import (
    AdminReviewOut,
    AdminStatsOut,
    AdminStatsWindowOut,
    AdminUserOut,
    AuditOut,
    BadgesIn,
    DisputeOut,
    PaymentOut,
    PolicyAcceptanceOut,
    PublicTutorOut,
    ResolveDisputeIn,
    RevenueOut,
    TutorOut,
)
from app.services import admin as admin_service
from app.services import admin_users, policies, reviews

router = APIRouter(prefix="/admin", tags=["admin"])
GatewayDep = Annotated[PaymentGateway, Depends(get_gateway)]


def _user_out(row: admin_users.UserRow) -> AdminUserOut:
    out = AdminUserOut.model_validate(row.profile)
    return out.model_copy(update={"email": row.email, "email_confirmed": row.email_confirmed})


@router.get("/users", response_model=list[AdminUserOut])
async def users(
    _: AdminDep,
    session: SessionDep,
    q: Annotated[str, Query(max_length=100)] = "",
    limit: Annotated[int, Query(ge=1, le=admin_users.PAGE_MAX)] = admin_users.PAGE_MAX,
) -> list[AdminUserOut]:
    """Newest first; `q` matches display name or email (case-insensitive)."""
    return [_user_out(r) for r in await admin_users.search_users(session, q, limit)]


@router.post("/users/{user_id}/make-admin", response_model=AdminUserOut)
async def make_admin(user_id: uuid.UUID, admin: AdminDep, session: SessionDep) -> AdminUserOut:
    return _user_out(await admin_users.make_admin(session, admin, user_id))


@router.post("/users/{user_id}/remove-admin", response_model=AdminUserOut)
async def remove_admin(user_id: uuid.UUID, admin: AdminDep, session: SessionDep) -> AdminUserOut:
    return _user_out(await admin_users.remove_admin(session, admin, user_id))


@router.post("/users/{user_id}/send-password-reset", status_code=204)
async def send_password_reset(user_id: uuid.UUID, admin: AdminDep, session: SessionDep) -> None:
    """Emails the user a reset link. The link is never shown to the admin."""
    await admin_users.send_auth_email(session, admin, user_id, "password_reset")


@router.post("/users/{user_id}/resend-confirmation", status_code=204)
async def resend_confirmation(user_id: uuid.UUID, admin: AdminDep, session: SessionDep) -> None:
    await admin_users.send_auth_email(session, admin, user_id, "confirmation")


@router.post("/users/{user_id}/{action}", response_model=AdminUserOut)
async def set_active(
    user_id: uuid.UUID,
    action: Literal["suspend", "reactivate"],
    admin: AdminDep,
    session: SessionDep,
) -> AdminUserOut:
    p = await admin_service.set_user_active(session, admin, user_id, action == "reactivate")
    return AdminUserOut.model_validate(p)


@router.get("/tutors", response_model=list[PublicTutorOut])
async def tutors(
    _: AdminDep, session: SessionDep, status: Literal["pending", "approved", "rejected"] = "pending"
) -> list[PublicTutorOut]:
    rows = (
        await session.execute(
            select(TutorProfile, Profile.display_name)
            .join(Profile, Profile.id == TutorProfile.user_id)
            .where(TutorProfile.status == status)
            .order_by(TutorProfile.created_at)
            .limit(500)
        )
    ).all()
    badges = await reviews.badges_for(session, {tp.user_id for tp, _ in rows})
    return [
        PublicTutorOut.model_validate(
            {
                **TutorOut.model_validate(tp).model_dump(),
                "display_name": n,
                "badges": badges[tp.user_id],
            }
        )
        for tp, n in rows
    ]


@router.put("/tutors/{tutor_id}/badges", response_model=list[str])
async def set_badges(
    tutor_id: uuid.UUID, body: BadgesIn, admin: AdminDep, session: SessionDep
) -> list[str]:
    """Replace the tutor's verification badges (ID checked, subject tested, background checked)."""
    return await reviews.set_badges(session, admin, tutor_id, list(body.badges))


@router.get("/reviews", response_model=list[AdminReviewOut])
async def all_reviews(_: AdminDep, session: SessionDep) -> list[AdminReviewOut]:
    rows = (
        await session.execute(select(Review).order_by(Review.created_at.desc()).limit(500))
    ).scalars()
    return [AdminReviewOut.model_validate(r) for r in rows]


@router.post("/reviews/{review_id}/{action}", response_model=AdminReviewOut)
async def moderate_review(
    review_id: uuid.UUID,
    action: Literal["hide", "unhide"],
    admin: AdminDep,
    session: SessionDep,
) -> AdminReviewOut:
    rev = await reviews.set_hidden(session, admin, review_id, action == "hide")
    return AdminReviewOut.model_validate(rev)


@router.post("/tutors/{tutor_id}/{decision}", response_model=TutorOut)
async def decide_tutor(
    tutor_id: uuid.UUID,
    decision: Literal["approve", "reject"],
    admin: AdminDep,
    session: SessionDep,
) -> TutorOut:
    status = "approved" if decision == "approve" else "rejected"
    return TutorOut.model_validate(
        await admin_service.set_tutor_status(session, admin, tutor_id, status)
    )


@router.get("/disputes", response_model=list[DisputeOut])
async def disputes(_: AdminDep, session: SessionDep) -> list[DisputeOut]:
    rows = (
        await session.execute(select(Dispute).order_by(Dispute.created_at.desc()).limit(500))
    ).scalars()
    return [DisputeOut.model_validate(d) for d in rows]


@router.post("/disputes/{dispute_id}/resolve", response_model=DisputeOut)
async def resolve(
    dispute_id: uuid.UUID,
    body: ResolveDisputeIn,
    admin: AdminDep,
    session: SessionDep,
    gateway: GatewayDep,
) -> DisputeOut:
    d = await admin_service.resolve_dispute(
        session, gateway, admin, dispute_id, body.outcome, body.note
    )
    return DisputeOut.model_validate(d)


@router.get("/payments", response_model=list[PaymentOut])
async def payments(_: AdminDep, session: SessionDep) -> list[PaymentOut]:
    rows = (
        await session.execute(select(Payment).order_by(Payment.created_at.desc()).limit(200))
    ).scalars()
    return [PaymentOut.model_validate(p) for p in rows]


@router.get("/revenue", response_model=RevenueOut)
async def revenue(_: AdminDep, session: SessionDep) -> RevenueOut:
    s = await admin_service.revenue_summary(session, get_settings().platform_fee_bps)
    return RevenueOut(**s.__dict__)


@router.get("/stats", response_model=AdminStatsOut)
async def stats(_: AdminDep, session: SessionDep) -> AdminStatsOut:
    """Dashboard numbers over the last 7 and 30 days. Read-only."""
    return AdminStatsOut(
        disputes_open_now=await admin_service.open_disputes(session),
        windows=[
            AdminStatsWindowOut.model_validate(await admin_service.window_stats(session, d))
            for d in (7, 30)
        ],
    )


@router.get("/audit", response_model=list[AuditOut])
async def audit_log(_: AdminDep, session: SessionDep) -> list[AuditOut]:
    rows = (
        await session.execute(select(AuditLog).order_by(AuditLog.id.desc()).limit(200))
    ).scalars()
    return [AuditOut.model_validate(a) for a in rows]


@router.get("/policy-acceptances", response_model=list[PolicyAcceptanceOut])
async def policy_acceptances(_: AdminDep, session: SessionDep) -> list[PolicyAcceptanceOut]:
    """Every policy acceptance on record, newest first (the admin page exports it as CSV)."""
    rows = (
        await session.execute(
            select(PolicyAcceptance, Profile)
            .join(Profile, Profile.id == PolicyAcceptance.user_id)
            .order_by(PolicyAcceptance.accepted_at.desc())
            .limit(5000)
        )
    ).all()

    def guardian(a: PolicyAcceptance, p: Profile) -> dict[str, object]:
        """A guardian row is a student's REQUEST; it counts only once that same guardian
        approved from their own account. A row for a guardian since replaced has no status."""
        if a.accepted_by != "guardian" or a.email.strip().lower() != (
            (p.guardian_email or "").strip().lower()
        ):
            return {}
        state = policies.consent_state(p)
        decided = state in ("verified", "declined")
        return {
            "guardian_status": state,
            "guardian_verified_at": p.guardian_consent_decided_at if decided else None,
            "guardian_verified_by": p.guardian_consent_decided_by if decided else None,
        }

    return [
        PolicyAcceptanceOut.model_validate(
            {
                **{c: getattr(a, c) for c in PolicyAcceptanceOut.model_fields if hasattr(a, c)},
                "account_name": p.display_name,
                "role": p.role,
                **guardian(a, p),
            }
        )
        for a, p in rows
    ]
