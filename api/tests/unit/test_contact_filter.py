import pytest

from app.services.contact_filter import REDACTED, redact


@pytest.mark.parametrize(
    "text",
    [
        "email me at kai.moana@gmail.com",
        "kai (at) gmail (dot) com",
        "call 555-123-4567",
        "text me (555) 123 4567",
        "+44 7911 123456",
        "+15551234567",
        "5551234567",
        "my snap: kaim00",
        "add me on insta @kai.m",
        "discord is kaim#1",
        "https://instagram.com/kai",
        "wa.me/15551234567",
        "dm @kai_moana",
    ],
)
def test_contact_info_is_removed(text: str) -> None:
    out = redact(text)
    assert REDACTED in out
    for leak in ("gmail", "4567", "123456", "kaim00", "kai.m", "kai_moana", "instagram.com"):
        assert leak not in out


@pytest.mark.parametrize(
    "text",
    [
        "Happy to help with derivatives",
        "x = 3.14159265 and y = 2026",
        "the answer is 1234567",
        "see chapter 12, problems 3-14",
        "f(x) = 2x + 3 at x = 4",
        "draw a line: y = mx + b",
        "on 2026-11-30 at 5pm",
    ],
)
def test_ordinary_tutoring_text_is_kept(text: str) -> None:
    assert redact(text) == text
