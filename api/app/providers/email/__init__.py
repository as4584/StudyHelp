"""Email providers. The fake one (default, tests, demo) records what would have been sent;
SMTP is used only when SMTP_HOST/PORT/USER/PASSWORD/FROM are all set in the environment.
"""

import asyncio
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from functools import lru_cache
from typing import Protocol

from app.core.config import Settings, get_settings


class EmailError(Exception):
    pass


@dataclass(frozen=True)
class OutgoingEmail:
    to: str
    subject: str
    text: str
    html: str
    headers: dict[str, str] = field(default_factory=dict)


class EmailProvider(Protocol):
    name: str

    async def send(self, mail: OutgoingEmail) -> None: ...


class FakeEmailProvider:
    """Keeps sent mail in memory; `fail_next` simulates an outage for retry tests."""

    name = "fake"

    def __init__(self) -> None:
        self.sent: list[OutgoingEmail] = []
        self.fail_next = 0

    async def send(self, mail: OutgoingEmail) -> None:
        if self.fail_next > 0:
            self.fail_next -= 1
            raise EmailError("fake outage")
        self.sent.append(mail)


def build_message(sender: str, mail: OutgoingEmail, reply_to: str = "") -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = sender
    if reply_to:
        msg["Reply-To"] = reply_to
    msg["To"] = mail.to
    msg["Subject"] = mail.subject
    for k, v in mail.headers.items():
        msg[k] = v
    msg.set_content(mail.text)
    msg.add_alternative(mail.html, subtype="html")
    return msg


class SmtpEmailProvider:
    name = "smtp"

    def __init__(self, settings: Settings) -> None:
        self._s = settings

    def _send_sync(self, mail: OutgoingEmail) -> None:
        s = self._s
        msg = build_message(s.smtp_from, mail, s.smtp_reply_to)
        ctx = ssl.create_default_context()
        try:
            if s.smtp_port == 465:
                with smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, context=ctx, timeout=15) as c:
                    c.login(s.smtp_user, s.smtp_password)
                    c.send_message(msg)
            else:
                with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15) as c:
                    c.starttls(context=ctx)
                    c.login(s.smtp_user, s.smtp_password)
                    c.send_message(msg)
        except (OSError, smtplib.SMTPException) as exc:
            raise EmailError(f"smtp: {type(exc).__name__}") from exc

    async def send(self, mail: OutgoingEmail) -> None:
        await asyncio.to_thread(self._send_sync, mail)


@lru_cache
def get_email_provider() -> EmailProvider:
    s = get_settings()
    if s.smtp_configured:
        return SmtpEmailProvider(s)
    return FakeEmailProvider()
