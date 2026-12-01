"""Email notifications for people who are not on the site.

Flow: a service calls `notify(...)` inside the SAME transaction as the event (a bid, a hire, a
payment...). That writes one `notification_outbox` row, unique per event (`dedupe_key`), so a
retried request or webhook never emails twice, and a rolled-back event never emails at all.
After the response is sent, a background task delivers due rows; the cron endpoint retries
failures and sends delayed chat emails. Sending never blocks or fails the request.
"""

import base64
import hashlib
import hmac
import html
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import get_sessionmaker
from app.core.errors import TooMany
from app.models.entities import (
    ConversationRead,
    GuardianLink,
    NotificationOutbox,
    NotificationPreference,
    Profile,
)
from app.observability.logging import event
from app.providers.email import EmailError, EmailProvider, OutgoingEmail, get_email_provider

log = logging.getLogger("notifications")

# Each kind can be switched off on its own. Roles: who can receive it.
KINDS: dict[str, tuple[str, ...]] = {
    "offer_received": ("student",),
    "hired": ("tutor",),
    "payment_received": ("tutor",),
    "new_message": ("student", "tutor"),
    "task_delivered": ("student",),
    "dispute_opened": ("student", "tutor"),
    "dispute_resolved": ("student", "tutor"),
    "session_reminder": ("student", "tutor"),
    "chargeback": ("admin",),
}
ALL = "all"
MAX_ATTEMPTS = 5

# ---------------------------------------------------------------------------- templates
# English + Spanish; any other preferred language falls back to English.
# Placeholders: {name} (the other person), {title} (the request), {amount}.
TEMPLATES: dict[str, dict[str, tuple[str, str, str]]] = {
    # kind: {lang: (subject, line, button)}
    "offer_received": {
        "en": (
            "{name} sent you an offer",
            "{name} offered to help with “{title}” for {amount}.",
            "See the offer",
        ),
        "es": (
            "{name} te envió una oferta",
            "{name} se ofreció a ayudarte con “{title}” por {amount}.",
            "Ver la oferta",
        ),
    },
    "hired": {
        "en": (
            "You were hired by {name}",
            "{name} accepted your offer for “{title}”.",
            "Message {name}",
        ),
        "es": (
            "{name} te contrató",
            "{name} aceptó tu oferta para “{title}”.",
            "Escribir a {name}",
        ),
    },
    "payment_received": {
        "en": (
            "Payment received for “{title}”",
            "{name} paid for “{title}”. You'll earn {amount}. You can start the session now.",
            "Open the session",
        ),
        "es": (
            "Pago recibido para “{title}”",
            "{name} pagó “{title}”. Recibirás {amount}. Ya puedes empezar la sesión.",
            "Abrir la sesión",
        ),
    },
    "new_message": {
        "en": (
            "New message from {name}",
            "{name} sent you a message about “{title}”.",
            "Read and reply",
        ),
        "es": (
            "Nuevo mensaje de {name}",
            "{name} te envió un mensaje sobre “{title}”.",
            "Leer y responder",
        ),
    },
    "task_delivered": {
        "en": (
            "{name} delivered “{title}”",
            "{name} delivered the work for “{title}”. Take a look and let them know how it went.",
            "See the delivery",
        ),
        "es": (
            "{name} entregó “{title}”",
            "{name} entregó el trabajo de “{title}”. Revísalo y cuéntale qué te pareció.",
            "Ver la entrega",
        ),
    },
    "dispute_opened": {
        "en": (
            "A dispute was opened on “{title}”",
            "{name} opened a dispute on “{title}”. Our team will review it and get back to you.",
            "Open the request",
        ),
        "es": (
            "Se abrió una disputa en “{title}”",
            "{name} abrió una disputa en “{title}”. Nuestro equipo la revisará y te responderá.",
            "Abrir la solicitud",
        ),
    },
    "dispute_resolved": {
        "en": (
            "The dispute on “{title}” was resolved",
            "Our team resolved the dispute on “{title}”: {name}.",
            "Open the request",
        ),
        "es": (
            "Se resolvió la disputa en “{title}”",
            "Nuestro equipo resolvió la disputa en “{title}”: {name}.",
            "Abrir la solicitud",
        ),
    },
    # Sent to an email address, not an account: the parent may not have signed up yet.
    "guardian_invite": {
        "en": (
            "{name} invited you to follow their tutoring sessions",
            "{name} would like you to see their StudyHelp sessions: when they are, how they "
            "went and what they cost. You won't see their private messages. Sign up or sign in "
            "with this email address ({email}) and accept the invite.",
            "See the invite",
        ),
        "es": (
            "{name} te invitó a seguir sus sesiones de tutoría",
            "{name} quiere que veas sus sesiones en StudyHelp: cuándo son, cómo fueron y cuánto "
            "costaron. No verás sus mensajes privados. Regístrate o inicia sesión con este correo "
            "({email}) y acepta la invitación.",
            "Ver la invitación",
        ),
    },
    # Sent to an address: asks the parent to approve a student under 18 from their own account.
    "guardian_consent_request": {
        "en": (
            "{name} needs your approval to book tutoring sessions",
            "{name} says you are their parent or guardian. Students under 18 can't book "
            "sessions on StudyHelp until a parent or guardian approves. To approve (or decline), "
            "sign up or sign in with this email address ({email}). If you don't know {name}, "
            "you can ignore this email.",
            "Approve or decline",
        ),
        "es": (
            "{name} necesita tu aprobación para reservar sesiones de tutoría",
            "{name} dice que eres su madre, padre o tutor legal. Los estudiantes menores de 18 "
            "años no pueden reservar sesiones en StudyHelp hasta que un adulto responsable lo "
            "apruebe. Para aprobar (o rechazar), regístrate o inicia sesión con este correo "
            "({email}). Si no conoces a {name}, puedes ignorar este correo.",
            "Aprobar o rechazar",
        ),
    },
    "session_reminder": {
        "en": (
            "Your session starts in 15 minutes",
            "Your session with {name} for “{title}” starts in 15 minutes.",
            "Join the call",
        ),
        "es": (
            "Tu sesión empieza en 15 minutos",
            "Tu sesión con {name} para “{title}” empieza en 15 minutos.",
            "Unirte a la llamada",
        ),
    },
    "chargeback": {
        "en": (
            "Chargeback update: “{title}”",
            "{name} disputed (or a dispute closed on) {amount} for “{title}”. Payouts for this"
            " session are frozen while it is open; check the payment ledger.",
            "Open admin",
        ),
        "es": (
            "Actualización de contracargo: “{title}”",
            "{name} disputó (o se cerró una disputa por) {amount} en “{title}”. Los pagos de"
            " esta sesión están congelados mientras siga abierta; revisa el registro de pagos.",
            "Abrir administración",
        ),
    },
}
CHROME = {
    "en": {
        "hi": "Hi {name},",
        "hi_anon": "Hi,",
        "manage": "Choose which emails you get",
        "unsubscribe": "Unsubscribe from these emails",
        "why": "You're getting this because you have a StudyHelp account.",
        "invited": "You're getting this because a StudyHelp student entered this address. "
        "If you don't know them, ignore this email; nothing else will be sent.",
        "release": "the payment was released to the tutor",
        "refund": "the payment was refunded to the student",
    },
    "es": {
        "hi": "Hola {name}:",
        "hi_anon": "Hola:",
        "manage": "Elige qué correos recibes",
        "unsubscribe": "Darte de baja de estos correos",
        "why": "Recibes este correo porque tienes una cuenta en StudyHelp.",
        "invited": "Recibes este correo porque un estudiante de StudyHelp escribió esta "
        "dirección. Si no lo conoces, ignora este correo; no te enviaremos nada más.",
        "release": "el pago se liberó al tutor",
        "refund": "el pago se reembolsó al estudiante",
    },
}


def _lang(preferred: str | None) -> str:
    return preferred if preferred in CHROME else "en"


def outcome_text(outcome: str, preferred: str | None) -> str:
    return CHROME[_lang(preferred)][outcome]


def money(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def render(
    kind: str,
    lang: str,
    *,
    recipient: str,
    params: dict[str, str],
    link: str,
    unsubscribe: str | None,
) -> tuple[str, str, str]:
    """Return (subject, plain text, html). Every user-supplied value is escaped in the HTML.
    `unsubscribe=None`: an email to an address with no account (a one-off invite), so the
    footer explains why it came instead of linking to preferences."""
    lang = _lang(lang)
    subject_t, line_t, button_t = TEMPLATES[kind][lang]
    c = CHROME[lang]
    prefs = f"{get_settings().web_base_url.rstrip('/')}/settings/notifications"
    plain = {k: " ".join(v.split()) for k, v in params.items()}  # no header/line injection
    subject = subject_t.format(**plain)[:200]
    line, button = line_t.format(**plain), button_t.format(**plain)
    name = " ".join(recipient.split())
    hi = c["hi"].format(name=name) if name else c["hi_anon"]
    footer = (
        f"{c['why']}\n{c['manage']}: {prefs}\n{c['unsubscribe']}: {unsubscribe}\n"
        if unsubscribe is not None
        else f"{c['invited']}\n"
    )
    body = f"{hi}\n\n{line}\n\n{button}: {link}\n\n—\n{footer}"
    esc = {k: html.escape(v) for k, v in plain.items()}
    a = 'style="color:#555"'
    page = (
        '<!doctype html><html><body style="font-family:Arial,sans-serif;color:#1a1a1a;'
        'line-height:1.5;max-width:560px;margin:0 auto;padding:16px">'
        f"<p>{html.escape(hi)}</p><p>{line_t.format(**esc)}</p>"
        f'<p><a href="{html.escape(link)}" style="display:inline-block;background:#1a1a1a;'
        'color:#fff;padding:10px 16px;border-radius:8px;text-decoration:none">'
        f"{button_t.format(**esc)}</a></p>"
        '<hr style="border:none;border-top:1px solid #ddd">'
        + (
            f'<p style="font-size:12px;color:#555">{html.escape(c["why"])}<br>'
            f'<a href="{html.escape(prefs)}" {a}>{html.escape(c["manage"])}</a> · '
            f'<a href="{html.escape(unsubscribe)}" {a}>{html.escape(c["unsubscribe"])}</a></p>'
            if unsubscribe is not None
            else f'<p style="font-size:12px;color:#555">{html.escape(c["invited"])}</p>'
        )
        + "</body></html>"
    )
    return subject, body, page


# ------------------------------------------------------------------- unsubscribe tokens


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _sig(payload: str) -> str:
    key = get_settings().notifications_signing_key.encode()
    return _b64(hmac.new(key, f"unsubscribe:{payload}".encode(), hashlib.sha256).digest())


def make_token(user_id: uuid.UUID, kind: str) -> str:
    payload = _b64(f"{user_id}:{kind}".encode())
    return f"{payload}.{_sig(payload)}"


def read_token(token: str) -> tuple[uuid.UUID, str] | None:
    """(user_id, kind) for a genuine token; None for anything forged or malformed."""
    try:
        payload, sig = token.split(".", 1)
        if not hmac.compare_digest(sig, _sig(payload)):
            return None
        raw = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)).decode()
        uid, kind = raw.split(":", 1)
        if kind != ALL and kind not in KINDS:
            return None
        return uuid.UUID(uid), kind
    except (ValueError, UnicodeDecodeError):
        return None


def unsubscribe_link(user_id: uuid.UUID, kind: str) -> str:
    base = get_settings().web_base_url.rstrip("/")
    return f"{base}/unsubscribe?token={make_token(user_id, kind)}"


# ------------------------------------------------------------------------- preferences


async def disabled_kinds(session: AsyncSession, user_id: uuid.UUID) -> set[str]:
    pref = await session.get(NotificationPreference, user_id)
    return set(pref.disabled) if pref else set()


async def set_disabled(session: AsyncSession, user_id: uuid.UUID, disabled: set[str]) -> None:
    values = sorted(disabled)
    stmt = pg_insert(NotificationPreference).values(user_id=user_id, disabled=values)
    stmt = stmt.on_conflict_do_update(
        index_elements=[NotificationPreference.user_id],
        set_={"disabled": values, "updated_at": func.now()},
    )
    await session.execute(stmt)


def kinds_for(role: str) -> list[str]:
    return [k for k, roles in KINDS.items() if role in roles]


async def _enabled(session: AsyncSession, user_id: uuid.UUID, kind: str) -> bool:
    off = await disabled_kinds(session, user_id)
    return ALL not in off and kind not in off


# ------------------------------------------------------------------------------ enqueue


def _schedule_delivery(session: AsyncSession) -> None:
    """Deliver after the response (and so after the event's commit), never during it."""
    background = session.info.get("background")
    if background is not None and not session.info.get("delivery_scheduled"):
        session.info["delivery_scheduled"] = True
        background.add_task(deliver_due)


async def notify(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    kind: str,
    dedupe_key: str,
    params: dict[str, str],
    link_path: str,
    conversation_id: uuid.UUID | None = None,
    delay_s: int = 0,
) -> bool:
    """Queue one email in the caller's transaction. Returns False when nothing was queued
    (preference off, no email address, inactive account, already queued, or the queueing
    itself failed). An email is a side effect: it must never fail the offer, hire, payment or
    dispute that triggered it, so it runs in a savepoint and errors are logged, not raised."""
    try:
        async with session.begin_nested():
            return await _queue(
                session,
                user_id=user_id,
                kind=kind,
                dedupe_key=dedupe_key,
                params=params,
                link_path=link_path,
                conversation_id=conversation_id,
                delay_s=delay_s,
            )
    except Exception:
        log.exception("notification not queued", extra={"kind": kind})
        return False


async def _queue(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    kind: str,
    dedupe_key: str,
    params: dict[str, str],
    link_path: str,
    conversation_id: uuid.UUID | None,
    delay_s: int,
) -> bool:
    if not await _enabled(session, user_id, kind):
        return False
    profile = await session.get(Profile, user_id)
    if profile is None or not profile.is_active:
        return False
    # Supabase keeps the auth schema closed to app roles; public.user_email() (migration
    # 0017) is a narrow SECURITY DEFINER lookup that returns only this one address.
    email = await session.scalar(text("select public.user_email(:id)"), {"id": user_id})
    if not email:
        return False
    link = f"{get_settings().web_base_url.rstrip('/')}{link_path}"
    subject, body, page = render(
        kind,
        profile.preferred_language,
        recipient=profile.display_name,
        params=params,
        link=link,
        unsubscribe=unsubscribe_link(user_id, kind),
    )
    stmt = (
        pg_insert(NotificationOutbox)
        .values(
            user_id=user_id,
            kind=kind,
            dedupe_key=dedupe_key,
            conversation_id=conversation_id,
            to_email=email,
            subject=subject,
            text_body=body,
            html_body=page,
            send_after=func.now() + timedelta(seconds=delay_s),
        )
        .on_conflict_do_nothing(index_elements=["dedupe_key"])
        .returning(NotificationOutbox.id)
    )
    queued = (await session.execute(stmt)).scalar_one_or_none() is not None
    if queued:
        _schedule_delivery(session)
    return queued


async def confirmed_email(session: AsyncSession, user_id: uuid.UUID) -> str:
    """The user's sign-in email, lower-cased, ONLY if Supabase has confirmed it; else "".
    Token claims are not proof of ownership (an unconfirmed sign-up still gets a token)."""
    email = await session.scalar(text("select public.user_confirmed_email(:id)"), {"id": user_id})
    return (email or "").strip().lower()


# Address-only guardian emails a student can cause (consent requests + invites).
GUARDIAN_MAIL_PER_DAY = 5
GUARDIAN_MAIL_LIFETIME = 20
GUARDIAN_RECIPIENT_COOLDOWN = timedelta(minutes=10)
GUARDIAN_KINDS = ("guardian_consent_request", "guardian_invite")


async def check_guardian_mail(session: AsyncSession, student_id: uuid.UUID, to_email: str) -> None:
    """Refuse (429) a new address-only guardian email past the per-student caps or while the
    recipient address was emailed moments ago because of another student (stops using us to spam
    a stranger)."""
    invites = select(func.concat("guardian_invite:", GuardianLink.id)).where(
        GuardianLink.student_id == student_id
    )
    own = (NotificationOutbox.dedupe_key.like(f"guardian_consent:{student_id}:%")) | (
        NotificationOutbox.dedupe_key.in_(invites)
    )
    mine = (
        select(NotificationOutbox.created_at)
        .where(
            NotificationOutbox.user_id.is_(None),
            NotificationOutbox.kind.in_(GUARDIAN_KINDS),
            own,
        )
        .subquery()
    )
    day_ago = datetime.now(UTC) - timedelta(days=1)
    total, today = (
        await session.execute(
            select(func.count(), func.count().filter(mine.c.created_at >= day_ago)).select_from(
                mine
            )
        )
    ).one()
    if total >= GUARDIAN_MAIL_LIFETIME or today >= GUARDIAN_MAIL_PER_DAY:
        raise TooMany("too many parent or guardian emails; please contact support")
    recent = await session.scalar(
        select(func.count()).where(
            NotificationOutbox.user_id.is_(None),
            NotificationOutbox.kind.in_(GUARDIAN_KINDS),
            func.lower(NotificationOutbox.to_email) == to_email.strip().lower(),
            NotificationOutbox.created_at >= datetime.now(UTC) - GUARDIAN_RECIPIENT_COOLDOWN,
            # A student's own resend is limited by the caps above (and hourly resend), not this.
            ~own,
        )
    )
    if recent:
        raise TooMany("that address was emailed a few minutes ago; please try again later")


async def notify_address(
    session: AsyncSession,
    *,
    to_email: str,
    kind: str,
    dedupe_key: str,
    params: dict[str, str],
    link_path: str,
    lang: str = "en",
    quota_student: uuid.UUID | None = None,
) -> bool:
    """Queue one email to an address that may have no account yet (a guardian invite).
    No preferences apply (there is no account to hold them); `dedupe_key` keeps it to one.
    `quota_student`: enforce that student's guardian-email caps when this would be new mail."""
    if quota_student is not None:
        already = await session.scalar(
            select(func.count()).where(NotificationOutbox.dedupe_key == dedupe_key)
        )
        if not already:
            await check_guardian_mail(session, quota_student, to_email)
    link = f"{get_settings().web_base_url.rstrip('/')}{link_path}"
    subject, body, page = render(
        kind, lang, recipient="", params=params, link=link, unsubscribe=None
    )
    stmt = (
        pg_insert(NotificationOutbox)
        .values(
            user_id=None,
            kind=kind,
            dedupe_key=dedupe_key,
            to_email=to_email,
            subject=subject,
            text_body=body,
            html_body=page,
            send_after=func.now(),
        )
        .on_conflict_do_nothing(index_elements=["dedupe_key"])
        .returning(NotificationOutbox.id)
    )
    queued = (await session.execute(stmt)).scalar_one_or_none() is not None
    if queued:
        _schedule_delivery(session)
    return queued


async def notify_message(
    session: AsyncSession,
    *,
    recipient_id: uuid.UUID,
    sender_name: str,
    title: str,
    task_id: uuid.UUID,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
) -> bool:
    """Chat email, debounced: at most one per conversation per window, sent after a delay and
    skipped if the person reads the chat in the meantime."""
    s = get_settings()
    # Serialize concurrent messages to the same person in the same chat.
    await session.execute(
        text("select pg_advisory_xact_lock(hashtext(:k))"),
        {"k": f"notify:{recipient_id}:{conversation_id}"},
    )
    recent = await session.scalar(
        select(func.count(NotificationOutbox.id)).where(
            NotificationOutbox.user_id == recipient_id,
            NotificationOutbox.conversation_id == conversation_id,
            NotificationOutbox.status != "skipped",
            NotificationOutbox.created_at
            > func.now() - timedelta(seconds=s.notify_message_window_s),
        )
    )
    if recent:
        return False
    return await notify(
        session,
        user_id=recipient_id,
        kind="new_message",
        dedupe_key=f"message:{message_id}:{recipient_id}",
        params={"name": sender_name, "title": title},
        link_path=f"/tasks/{task_id}#chat",
        conversation_id=conversation_id,
        delay_s=s.notify_message_delay_s,
    )


# ----------------------------------------------------------------------------- delivery


async def _should_skip(session: AsyncSession, row: NotificationOutbox) -> bool:
    if row.user_id is None:
        return False  # an address-only email (guardian invite): no account, no preferences
    if not await _enabled(session, row.user_id, row.kind):
        return True  # switched off or unsubscribed after it was queued
    if row.kind == "session_reminder" and not await _reminder_still_valid(session, row):
        return True  # the session moved or is no longer confirmed
    if row.conversation_id is not None:
        last_read = await session.scalar(
            select(ConversationRead.last_read_at).where(
                ConversationRead.conversation_id == row.conversation_id,
                ConversationRead.user_id == row.user_id,
            )
        )
        if last_read is not None and last_read >= row.created_at:
            return True  # they came back and read it
    return False


async def deliver_due(
    now: datetime | None = None, provider: EmailProvider | None = None, limit: int = 50
) -> dict[str, int]:
    """Send due outbox rows one at a time (row-locked, so parallel runs never double-send)."""
    provider = provider or get_email_provider()
    counts = {"sent": 0, "skipped": 0, "retry": 0, "failed": 0}
    try:
        async with get_sessionmaker()() as session:
            for _ in range(limit):
                at = now or datetime.now(UTC)
                row = (
                    await session.execute(
                        select(NotificationOutbox)
                        .where(
                            NotificationOutbox.status == "pending",
                            NotificationOutbox.send_after <= at,
                        )
                        .order_by(NotificationOutbox.send_after)
                        .limit(1)
                        .with_for_update(skip_locked=True)
                    )
                ).scalar_one_or_none()
                if row is None:
                    break
                if await _should_skip(session, row):
                    row.status = "skipped"
                    counts["skipped"] += 1
                else:
                    try:
                        await provider.send(_outgoing(row))
                        row.status, row.sent_at = "sent", datetime.now(UTC)
                        counts["sent"] += 1
                    except EmailError as exc:
                        row.attempts += 1
                        row.last_error = str(exc)[:200]
                        if row.attempts >= MAX_ATTEMPTS:
                            row.status = "failed"
                            counts["failed"] += 1
                        else:
                            row.send_after = at + timedelta(minutes=5 * row.attempts)
                            counts["retry"] += 1
                        event(log, "email.failed", logging.WARNING, kind=row.kind, error=str(exc))
                await session.commit()
    except Exception as exc:  # never let a background send surface as a request error
        event(log, "email.delivery_crashed", logging.ERROR, error=type(exc).__name__)
    return counts


REMINDER_LEAD = timedelta(minutes=15)


def reminder_key(task_id: uuid.UUID, starts_at: datetime, user_id: uuid.UUID) -> str:
    return f"session_reminder:{task_id}:{int(starts_at.timestamp())}:{user_id}"


async def _reminder_still_valid(session: AsyncSession, row: NotificationOutbox) -> bool:
    from app.models.entities import TaskSession

    _, task_id, ts, _ = row.dedupe_key.split(":")
    current = await session.get(TaskSession, uuid.UUID(task_id))
    return (
        current is not None
        and current.status == "confirmed"
        and int(current.starts_at.timestamp()) == int(ts)
    )


async def queue_session_reminders(
    session: AsyncSession,
    *,
    task_id: uuid.UUID,
    title: str,
    starts_at: datetime,
    names: dict[uuid.UUID, str],
) -> None:
    """One reminder per person, due 15 minutes before a confirmed session. If the session is
    moved later, the old reminder is skipped at delivery and a new one is queued."""
    delay = (starts_at - REMINDER_LEAD - datetime.now(UTC)).total_seconds()
    for user_id, other in names.items():
        await notify(
            session,
            user_id=user_id,
            kind="session_reminder",
            dedupe_key=reminder_key(task_id, starts_at, user_id),
            params={"name": other, "title": title},
            link_path=f"/tasks/{task_id}/call",
            delay_s=max(0, int(delay)),
        )


def _outgoing(row: NotificationOutbox) -> OutgoingEmail:
    headers = (
        {"List-Unsubscribe": f"<{unsubscribe_link(row.user_id, row.kind)}>"}
        if row.user_id is not None
        else {}
    )
    return OutgoingEmail(
        to=row.to_email,
        subject=row.subject,
        text=row.text_body,
        html=row.html_body,
        headers=headers,
    )


def params(**kw: Any) -> dict[str, str]:
    return {k: str(v) for k, v in kw.items()}
