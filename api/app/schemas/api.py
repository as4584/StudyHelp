"""Request/response contracts. Clients never send user ids or roles for themselves."""

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    computed_field,
    field_validator,
    model_validator,
)

from app.core.config import get_settings
from app.providers.translation.languages import enabled_codes

# Only languages that passed the translation eval can be chosen.
LANG_PATTERN = "^(" + "|".join(enabled_codes()) + ")$"
Lang = Field(pattern=LANG_PATTERN)
Level = Literal["high_school", "college"]
# A client-resized profile photo as a data URL; "" clears it.
AVATAR_PATTERN = r"^(|data:image/(jpeg|png|webp);base64,[A-Za-z0-9+/=]+)$"
# No leading dot: rules out "." / ".." path segments and hidden files.
SAFE_STEM = r"[\w\- ()][\w.\- ()]*"
EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
# Trimmed before the length check, so a name or message of only spaces is a 422.
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
MessageBody = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
]
# What each upload can be: the same types the pickers offer. Nothing executable or renderable
# as a page (.exe, .html, .svg) can be stored and handed out behind a signed link.


def check_zone(v: str) -> str:
    """A real IANA time zone name, or a 422."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        ZoneInfo(v)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise ValueError("unknown time zone") from e
    return v


def Text(min_length: int = 1, max_length: int = 5000) -> object:
    """Free text that must say something: surrounding spaces are trimmed before the length
    checks, so a field of only spaces is refused."""
    return Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=min_length, max_length=max_length),
    ]


Subject = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
TASK_FILE_TYPES = r"(pdf|png|jpe?g|webp|gif|heic|mp4|mov|webm)"
TUTOR_DOC_TYPES = r"(pdf|png|jpe?g|webp|heic|doc|docx)"
TASK_FILENAME = rf"(?i)^{SAFE_STEM}\.{TASK_FILE_TYPES}$"
TUTOR_DOC_FILENAME = rf"(?i)^{SAFE_STEM}\.{TUTOR_DOC_TYPES}$"


def _session_price(cents: int) -> int:
    s = get_settings()
    if not s.price_min_cents <= cents <= s.price_max_cents:
        raise ValueError(
            f"Session prices are ${s.price_min_cents / 100:.0f}-${s.price_max_cents / 100:.0f}"
        )
    return cents


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ----------------------------------------------------------------- profiles / tutors


class PolicyAcceptIn(BaseModel):
    """Acceptance of the caller's sign-up policy. Tutors' full name is their e-signature."""

    agree: Literal[True]  # the unchecked box never creates an acceptance
    full_name: str = Field(min_length=2, max_length=120)
    date_of_birth: date | None = None  # students
    guardian_name: str | None = Field(default=None, min_length=2, max_length=120)
    guardian_email: str | None = Field(default=None, max_length=254, pattern=EMAIL)
    guardian_consent: bool = False  # the parent/guardian ticks this; required before booking
    rules: list[bool] = Field(max_length=20)  # the policy's rule checklist, every box ticked

    # "before": the length limits then apply to the trimmed name, so "  a " is a 422, not a 500.
    @field_validator("full_name", "guardian_name", "guardian_email", mode="before")
    @classmethod
    def _strip(cls, v: object) -> object:
        return v.strip() if isinstance(v, str) else v


class GuardianConsentIn(BaseModel):
    """A parent/guardian's consent for a student under 18 who has already accepted the policy."""

    consent: Literal[True]
    guardian_name: str = Field(min_length=2, max_length=120)
    guardian_email: str = Field(max_length=254, pattern=EMAIL)

    @field_validator("guardian_name", "guardian_email", mode="before")
    @classmethod
    def _strip(cls, v: object) -> object:
        return v.strip() if isinstance(v, str) else v


class PolicyStatusOut(BaseModel):
    policy: str | None = None  # None: this role has no sign-up policy (admins)
    title: str | None = None
    version: str | None = None
    accepted: bool = False
    accepted_name: str | None = None
    date_of_birth: date | None = None
    minor: bool = False
    guardian_name: str | None = None
    guardian_email: str | None = None
    guardian_consent: bool = False  # True only once the guardian approved from their own account
    # none: no guardian named yet; pending: waiting for the guardian to approve.
    guardian_consent_status: Literal["none", "pending", "verified", "declined"] = "none"
    guardian_consent_at: datetime | None = None  # when the guardian approved or declined
    ready: bool = False  # tutors may send offers / students may book


class OnboardIn(BaseModel):
    role: Literal["student", "tutor", "guardian"]  # admin is never self-assignable
    display_name: DisplayName
    preferred_language: str = Lang
    # No account without accepting the role's policy. Guardians (read-only parent accounts)
    # have no sign-up policy of their own; their consent is recorded on the student's account.
    policy: PolicyAcceptIn | None = None
    # Single-use Cloudflare Turnstile token from the sign-up bot check; verified server-side.
    bot_token: str | None = Field(default=None, max_length=2048)

    @model_validator(mode="after")
    def _policy_for_role(self) -> "OnboardIn":
        if self.role != "guardian" and self.policy is None:
            raise ValueError("accept the policy for your role to continue")
        return self


class ProfilePatch(BaseModel):
    display_name: DisplayName | None = None
    preferred_language: str | None = Field(default=None, pattern=LANG_PATTERN)
    # A 256px JPEG from the photo picker is ~15-40 KB; this sits in every bid and tutor card.
    avatar_url: str | None = Field(default=None, max_length=100000, pattern=AVATAR_PATTERN)
    # An IANA zone name; "" clears it (the browser's zone is used instead).
    time_zone: str | None = Field(default=None, max_length=64)

    @field_validator("time_zone")
    @classmethod
    def _zone(cls, v: str | None) -> str | None:
        return check_zone(v) if v else v


class TutorApplicationIn(BaseModel):
    bio: str = Field(max_length=2000)
    subjects: list[Subject] = Field(min_length=1, max_length=10)
    # The subject shown first on the tutor's profile; must be one of `subjects`.
    main_subject: str | None = Field(default=None, max_length=80)
    years_experience: int | None = Field(default=None, ge=0, le=60)
    levels: list[Level] = Field(default=["high_school", "college"], min_length=1, max_length=2)
    hourly_rate_cents: int = Field(ge=100, le=100000)

    @model_validator(mode="after")
    def _main_subject_first(self) -> "TutorApplicationIn":
        if self.main_subject is not None:
            if self.main_subject not in self.subjects:
                raise ValueError("main_subject must be one of subjects")
            rest = [s for s in self.subjects if s != self.main_subject]
            self.subjects = [self.main_subject, *rest]
        # The same subject twice (in any letter case) is listed once.
        unique: dict[str, str] = {}
        for subject in self.subjects:
            unique.setdefault(subject.casefold(), subject)
        self.subjects = list(unique.values())
        return self


class TutorOut(ORM):
    user_id: uuid.UUID
    bio: str
    subjects: list[str]
    years_experience: int | None = None
    levels: list[str]
    hourly_rate_cents: int
    status: str
    payouts_enabled: bool
    rating_avg: float
    rating_count: int

    @computed_field  # type: ignore[prop-decorator]
    @property
    def main_subject(self) -> str | None:
        """Stored as the first subject, so subject search needs no extra column."""
        return self.subjects[0] if self.subjects else None


class PublicTutorOut(TutorOut):
    """What students see. Vetting status and payout setup are the tutor's business."""

    display_name: str
    avatar_url: str | None = None
    badges: list[str] = []  # admin-granted verification badges

    # Languages the tutor speaks (their own language today). Chat translates either way.
    languages: list[str] = []
    status: str = Field(default="approved", exclude=True)
    payouts_enabled: bool = Field(default=False, exclude=True)


class ProfileOut(ORM):
    id: uuid.UUID
    role: str
    display_name: str
    preferred_language: str
    is_active: bool
    avatar_url: str | None = None
    time_zone: str | None = None


class MeOut(BaseModel):
    profile: ProfileOut
    tutor: TutorOut | None
    premium: bool
    policy: PolicyStatusOut


# ----------------------------------------------------------------- tasks / bids


class TaskIn(BaseModel):
    subject: Subject
    title: Text(3, 140)  # type: ignore[valid-type]
    description: Text(1, 5000)  # type: ignore[valid-type]
    budget_cents: int
    language: str = Field(default="en", pattern=LANG_PATTERN)
    level: Level = "college"
    honor_code_ack: bool
    # "Book again": send the request only to a tutor this student has finished a session with.
    invited_tutor_id: uuid.UUID | None = None

    _budget = field_validator("budget_cents")(_session_price)


class TaskOut(ORM):
    id: uuid.UUID
    student_id: uuid.UUID
    subject: str
    title: str
    description: str
    budget_cents: int
    language: str
    level: str
    status: str
    hired_tutor_id: uuid.UUID | None
    accepted_bid_id: uuid.UUID | None
    invited_tutor_id: uuid.UUID | None = None
    delivery_note: str | None
    created_at: datetime
    reviewed: bool = False  # set on the single-task read: the student has left their review
    had_dispute: bool = False  # set on the single-task read: such tasks cannot be reviewed
    # Set on the "mine" list, only for the caller's own conversations (participants only).
    unread_count: int = 0  # messages from the other person since the caller last viewed the chat
    chat_opened: bool = False  # the caller has viewed this chat at least once
    counterpart_name: str | None = None  # the other participant's display name


class UnreadOut(BaseModel):
    count: int


class BidIn(BaseModel):
    amount_cents: int
    message: str = Field(default="", max_length=2000)

    _amount = field_validator("amount_cents")(_session_price)


class BidOut(ORM):
    id: uuid.UUID
    task_id: uuid.UUID
    tutor_id: uuid.UUID
    amount_cents: int
    message: str
    status: str
    created_at: datetime


class BidWithTutorOut(BidOut):
    tutor_name: str
    tutor_avatar_url: str | None
    tutor_rating_avg: float
    tutor_rating_count: int
    tutor_main_subject: str | None = None
    tutor_years_experience: int | None = None
    tutor_badges: list[str] = []


class HireIn(BaseModel):
    bid_id: uuid.UUID


class DeliverIn(BaseModel):
    note: Text(1, 5000)  # type: ignore[valid-type]


REVIEW_COMMENT_MAX = 1000
Badge = Literal["id_checked", "subject_tested", "background_checked"]


class ReviewIn(BaseModel):
    rating: int = Field(ge=1, le=5)
    # Trimmed first, so a comment of only spaces is stored as "".
    comment: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=REVIEW_COMMENT_MAX)
    ] = ""


class ReviewOut(ORM):
    id: uuid.UUID
    task_id: uuid.UUID
    tutor_id: uuid.UUID
    rating: int
    comment: str
    created_at: datetime
    updated_at: datetime | None = None
    editable_until: datetime | None = None  # set for the review's own student while editable


class PublicReviewOut(ORM):
    """A visible review on a tutor's card. No student identity beyond a first name."""

    id: uuid.UUID
    rating: int
    comment: str
    created_at: datetime
    student_first_name: str = ""


class AdminReviewOut(ReviewOut):
    student_id: uuid.UUID
    hidden_at: datetime | None = None


class BadgesIn(BaseModel):
    badges: list[Badge] = Field(max_length=3)


class DisputeIn(BaseModel):
    reason: Text(3, 2000)  # type: ignore[valid-type]


class DisputeOut(ORM):
    id: uuid.UUID
    task_id: uuid.UUID
    opened_by: uuid.UUID
    reason: str
    status: str
    resolution_note: str | None
    created_at: datetime


class ResolveDisputeIn(BaseModel):
    outcome: Literal["release", "refund"]
    note: str = Field(min_length=1, max_length=2000)


# ----------------------------------------------------------------- payments


class RedirectOut(BaseModel):
    url: str


class TipIn(BaseModel):
    amount_cents: Literal[200, 500, 1000]


class PaymentOut(ORM):
    id: uuid.UUID
    task_id: uuid.UUID
    amount_cents: int
    platform_fee_bps: int
    platform_fee_cents: int
    tutor_net_cents: int
    status: str
    created_at: datetime


class QuoteOut(BaseModel):
    task_id: uuid.UUID
    amount_cents: int
    platform_fee_bps: int
    platform_fee_cents: int
    tutor_net_cents: int


class TransferOut(ORM):
    id: uuid.UUID
    amount_cents: int
    status: str
    provider_transfer_id: str | None


class ReleaseOut(BaseModel):
    # queued: the transfer to the tutor is made later, after the chargeback hold (and once
    # their payout account is ready). Always true since payouts are held.
    queued: bool
    transfer: TransferOut | None = None
    payout_after: datetime | None = None


class TaskPaymentState(BaseModel):
    payment: PaymentOut | None
    transfer: TransferOut | None
    tips_cents: int


class WebhookAck(BaseModel):
    result: Literal["processed", "duplicate"]


# ----------------------------------------------------------------- chat / files


class MessageIn(BaseModel):
    body: MessageBody


class TranslationOut(ORM):
    target_language: str
    translated_body: str | None
    provider: str
    status: str


class MessageOut(BaseModel):
    id: uuid.UUID
    sender_id: uuid.UUID
    body: str
    source_language: str
    created_at: datetime
    translations: list[TranslationOut]


class ConversationOut(ORM):
    id: uuid.UUID
    task_id: uuid.UUID
    student_id: uuid.UUID
    tutor_id: uuid.UUID


class UploadIn(BaseModel):
    filename: str = Field(min_length=1, max_length=200, pattern=TASK_FILENAME)
    kind: Literal["rubric", "deliverable"] = "rubric"


class TutorDocumentIn(BaseModel):
    filename: str = Field(min_length=1, max_length=200, pattern=TUTOR_DOC_FILENAME)
    kind: Literal["qualification", "resume"] = "qualification"


class UploadOut(BaseModel):
    file_id: uuid.UUID
    upload_url: str
    token: str
    path: str


class FileOut(ORM):
    id: uuid.UUID
    kind: str
    filename: str
    created_at: datetime


# ----------------------------------------------------------------- AI


class AiChatIn(BaseModel):
    subject: str = Field(default="", max_length=60)


class AiChatOut(ORM):
    id: uuid.UUID
    subject: str


class AiChatSummaryOut(BaseModel):
    """One row of "My questions": what the student first asked, and when they last asked."""

    id: uuid.UUID
    subject: str
    preview: str
    questions: int
    last_asked_at: datetime


class AiQuotaOut(BaseModel):
    premium: bool
    period: Literal["day", "month"]
    used: int
    limit: int
    remaining: int
    resets_at: datetime


class VideoJoinOut(BaseModel):
    url: str
    token: str
    expires_at: datetime
    room: str
    identity: str
    recording: bool = False  # this call is being recorded right now


class VideoStatusOut(BaseModel):
    status: Literal["none", "created", "active", "ended"]
    joinable: bool
    # Recording is switched on: each participant must acknowledge the notice before joining.
    recording_notice: bool = False
    notice_acknowledged: bool = False
    recording: bool = False


class RecordingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    task_id: uuid.UUID
    status: Literal["starting", "active", "stopping", "complete", "failed"]
    duration_s: int | None
    started_at: datetime
    ended_at: datetime | None


class RecordingLinkOut(BaseModel):
    url: str
    expires_at: datetime


class WhiteboardOut(BaseModel):
    scene: dict[str, Any] | None
    version: int  # 0 until the first save
    updated_at: datetime | None
    read_only: bool = False  # frozen while a dispute is reviewed, kept as evidence


class WhiteboardIn(BaseModel):
    scene: dict[str, Any]
    base_version: int = Field(ge=0)  # the version this edit was made on; 409 if it moved on


class AiAskIn(BaseModel):
    question: str = Field(min_length=1, max_length=4000)


class AiExtractOut(BaseModel):
    text: str
    method: Literal["pdf-text", "vision"]
    pages: int
    truncated: bool


class AiMessageOut(ORM):
    id: uuid.UUID
    role: str
    content: str
    created_at: datetime


class TaskDraftOut(BaseModel):
    subject: str
    title: str
    description: str


# ----------------------------------------------------------------- admin


class AdminUserOut(ProfileOut):
    created_at: datetime
    # Admin-only fields: never on a non-admin response.
    email: str | None = None
    # None = unknown (Supabase Auth could not be asked).
    email_confirmed: bool | None = None
    # Photos stay out of the admin list (unused there, and up to ~500 x 30 KB per load).
    avatar_url: str | None = Field(default=None, exclude=True)


class RevenueOut(BaseModel):
    fee_bps: int
    gross_held_cents: int
    gross_released_cents: int
    platform_fees_earned_cents: int
    platform_fees_pending_cents: int
    tutor_payouts_cents: int
    refunded_cents: int
    tips_cents: int
    payments_count: int


class AdminStatsWindowOut(BaseModel):
    days: int
    signups: dict[str, int]  # by role: student / tutor / admin
    tasks_posted: int
    sessions_completed: int
    gross_paid_cents: int  # payments taken (held, released or refunded) in the window
    platform_fees_cents: int  # fees on payments released in the window
    refunded_cents: int
    disputes_opened: int
    disputes_resolved: int


class AdminStatsOut(BaseModel):
    disputes_open_now: int
    windows: list[AdminStatsWindowOut]


class PolicyAcceptanceOut(ORM):
    id: uuid.UUID
    user_id: uuid.UUID
    account_name: str
    role: str
    policy: str
    policy_version: str
    accepted_by: str
    full_name: str
    email: str
    accepted_at: datetime
    # Parent/guardian rows only: did the guardian confirm it from their own account?
    guardian_status: Literal["pending", "verified", "declined"] | None = None
    guardian_verified_at: datetime | None = None
    guardian_verified_by: uuid.UUID | None = None


class AuditOut(ORM):
    id: int
    actor_user_id: uuid.UUID | None
    action: str
    entity_type: str
    entity_id: str
    created_at: datetime


class HealthOut(BaseModel):
    status: str
    version: str
    git_sha: str
    environment: str
    providers: dict[str, str]


# ----------------------------------------------------------------- session recaps


class RecapOut(BaseModel):
    topics: str
    next_steps: str
    status: Literal["draft", "shared"]
    generated_by: str
    updated_at: datetime
    shared_at: datetime | None
    can_edit: bool = False  # the hired tutor, while the recap can still change


class RecapIn(BaseModel):
    topics: Text(1, 2000)  # type: ignore[valid-type]
    next_steps: Text(1, 2000)  # type: ignore[valid-type]
    share: bool = False  # true: the student (and their guardian) can now read it


# ----------------------------------------------------------------- guardians


class GuardianInviteIn(BaseModel):
    email: str = Field(max_length=254, pattern=EMAIL)

    @field_validator("email", mode="before")
    @classmethod
    def _strip(cls, v: object) -> object:
        return v.strip().lower() if isinstance(v, str) else v


class GuardianLinkOut(ORM):
    id: uuid.UUID
    guardian_email: str
    status: Literal["pending", "active", "revoked"]
    created_at: datetime
    accepted_at: datetime | None


class GuardianInviteOut(BaseModel):
    """A pending invite addressed to the signed-in guardian's email."""

    id: uuid.UUID
    student_name: str
    created_at: datetime


class GuardianConsentRequestOut(BaseModel):
    """A student under 18 asking the signed-in guardian (by email) to approve their account."""

    student_id: uuid.UUID
    student_name: str
    guardian_name: str
    status: Literal["pending", "declined"]


class GuardianChildOut(BaseModel):
    student_id: uuid.UUID
    display_name: str
    linked_at: datetime | None
    sessions: int
    spent_cents: int  # session payments held or released, plus tips paid; refunds excluded


class GuardianSessionOut(BaseModel):
    """What a guardian may see about one session: no chat, no files, no description."""

    task_id: uuid.UUID
    subject: str
    title: str
    status: str
    level: str
    tutor_name: str | None
    created_at: datetime
    updated_at: datetime
    paid_cents: int
    tip_cents: int
    recap: RecapOut | None  # only once the tutor has shared it


# ---------------------------------------------------------------- email notifications

NotificationKind = Literal[
    "offer_received",
    "hired",
    "payment_received",
    "new_message",
    "task_delivered",
    "dispute_opened",
    "dispute_resolved",
    "session_reminder",
    "chargeback",
]


class NotificationPrefOut(BaseModel):
    kind: NotificationKind
    enabled: bool


class NotificationPrefsOut(BaseModel):
    # The emails this person can get (by role), each on or off.
    items: list[NotificationPrefOut]


class NotificationPrefsIn(BaseModel):
    # Only the kinds listed change; the rest keep their current setting.
    enabled: dict[NotificationKind, bool]


class UnsubscribeIn(BaseModel):
    token: str = Field(min_length=10, max_length=300)


class UnsubscribeOut(BaseModel):
    # The email type that was turned off, or "all".
    kind: NotificationKind | Literal["all"]


# ---------------------------------------------------------------- scheduling
HHMM = Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$|^24:00$")]


class AvailabilityRange(BaseModel):
    weekday: int = Field(ge=0, le=6)  # 0 = Monday
    start: HHMM  # wall-clock time in the tutor's zone
    end: HHMM

    @model_validator(mode="after")
    def _order(self) -> "AvailabilityRange":
        if self.start >= self.end:
            raise ValueError("each range must end after it starts")
        return self


class AvailabilityIn(BaseModel):
    time_zone: str = Field(max_length=64)
    ranges: list[AvailabilityRange] = Field(max_length=70)
    blocked_dates: list[date] = Field(default_factory=list, max_length=366)

    @field_validator("time_zone")
    @classmethod
    def _zone(cls, v: str) -> str:
        return check_zone(v)


class AvailabilityOut(BaseModel):
    time_zone: str | None
    ranges: list[AvailabilityRange]
    blocked_dates: list[date]


class SlotsOut(BaseModel):
    tutor_time_zone: str | None
    duration_minutes: int
    slots: list[datetime]  # UTC start times, open and in the future


class SessionProposeIn(BaseModel):
    starts_at: datetime  # must carry an offset; stored in UTC

    @field_validator("starts_at")
    @classmethod
    def _aware(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            raise ValueError("include a time zone offset")
        return v


class SessionOut(BaseModel):
    task_id: uuid.UUID
    task_title: str
    starts_at: datetime
    ends_at: datetime
    status: str  # pending | confirmed
    proposed_by_me: bool
    can_accept: bool  # the other person proposed it and it is still pending
    other_name: str
