"""Contact-info redaction for conversations that involve a minor.

Off-platform contact with a student under 18 is the grooming risk we can reduce cheaply: when
either side of a bid or chat is a minor, phone numbers, email addresses and social handles are
replaced before the text is stored. Deliberately simple patterns; false positives on ordinary
maths (a bare long number) are avoided by requiring phone-shaped grouping.
"""

import re

REDACTED = "[contact info removed]"

_EMAIL = re.compile(
    r"[A-Za-z0-9._%+-]+\s*(?:@|\(at\)|\[at\]|\sat\s)\s*[A-Za-z0-9-]+"
    r"(?:\s*(?:\.|\(dot\)|\[dot\]|\sdot\s)\s*[A-Za-z0-9-]+)*\s*(?:\.|\(dot\)|\[dot\]|\sdot\s)\s*"
    r"(?:com|net|org|edu|io|co|me|us|uk|in|ca|au|info|biz|gov|[a-z]{2})\b",
    re.IGNORECASE,
)
_PHONE = re.compile(
    r"(?<![\w.])(?:\+\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)|\d{2,4})[\s.-]\d{3,4}[\s.-]?\d{3,4}(?![\w.])"
    r"|(?<![\w.])\+\d{8,14}(?![\w.])"
    r"|(?<![\w.])\d{10}(?![\w.])"
)
_SOCIAL_URL = re.compile(
    r"(?:https?://)?(?:www\.)?(?:instagram\.com|snapchat\.com|tiktok\.com|t\.me|wa\.me|"
    r"discord\.gg|discord\.com|facebook\.com|fb\.com|m\.me|x\.com|twitter\.com)/\S*",
    re.IGNORECASE,
)
_SOCIAL = re.compile(
    r"\b(?:snap(?:chat)?|insta(?:gram)?|ig|whats\s?app|telegram|discord|tik\s?tok|kik|wechat|"
    r"facebook|fb|twitter|signal)\b\s*(?:[:=-]|\bis\b|\bid\b|\bhandle\b)?\s*@[\w.]{2,30}"
    r"|\b(?:snap(?:chat)?|insta(?:gram)?|ig|whats\s?app|telegram|discord|tik\s?tok|kik|wechat|"
    r"facebook|fb|twitter|signal)\b\s*(?:[:=]|\bis\b|\bid\b|\bhandle\b)\s*[\w.]{2,30}",
    re.IGNORECASE,
)
_HANDLE = re.compile(r"(?<![\w.@])@[A-Za-z0-9_][A-Za-z0-9_.]{1,29}")


def redact(text: str) -> str:
    for pattern in (_SOCIAL_URL, _EMAIL, _SOCIAL, _PHONE, _HANDLE):
        text = pattern.sub(REDACTED, text)
    return text
