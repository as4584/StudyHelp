"""Outgoing email behind one tiny protocol, so a real notifications service can be wired in
later without touching callers. Until then the fake sender only logs and keeps an in-memory
outbox (tests read it); nothing leaves the machine."""

import logging
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

from app.observability.logging import event

log = logging.getLogger("email")


@dataclass(frozen=True)
class Email:
    to: str
    subject: str
    body: str


class EmailSender(Protocol):
    name: str

    async def send(self, email: Email) -> None: ...


class FakeEmailSender:
    name = "fake"

    def __init__(self) -> None:
        self.outbox: list[Email] = []

    async def send(self, email: Email) -> None:
        self.outbox = [*self.outbox[-99:], email]  # bounded: a long-running demo never grows
        event(log, "email.fake_sent", logging.INFO, subject=email.subject)


@lru_cache
def get_email_sender() -> EmailSender:
    return FakeEmailSender()
