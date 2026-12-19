"""Shared redaction for errors persisted, logged, or shown to users."""
from __future__ import annotations

import re

_SECRET_ASSIGNMENT = re.compile(
    r"(?i)(client[_ -]?secret|access[_ -]?token|refresh[_ -]?token)\s*[:=]\s*[^\s,;&]+"
)
_AUTH_HEADER = re.compile(r"(?i)(authorization\s*[:=]\s*)(?:basic|bearer)\s+[^\s,;]+")
_QUOTED_SECRET = re.compile(
    r"""(?ix)
    (?P<prefix>["'](?:client[_ -]?secret|access[_ -]?token|refresh[_ -]?token|
        authorization|set-cookie|cookie)["']\s*[:=]\s*)
    (?P<quote>["'])(?:\\.|(?! (?P=quote) ).)*?(?P=quote)
    """
)


def redact_sensitive_text(value: str | None) -> str | None:
    if value is None:
        return None
    result = _QUOTED_SECRET.sub(
        lambda match: match["prefix"] + match["quote"] + "<redacted>" + match["quote"], value
    )
    result = _AUTH_HEADER.sub(r"\1<redacted>", result)
    result = _SECRET_ASSIGNMENT.sub(lambda match: match.group(1) + "=<redacted>", result)
    result = re.sub(r"(?i)\bBasic\s+[A-Za-z0-9+/=]+", "Basic <redacted>", result)
    result = re.sub(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+", "Bearer <redacted>", result)
    result = re.sub(r"(?im)\b(?:set-cookie|cookie)\s*[:=][^\r\n]+", "Cookie: <redacted>", result)
    result = re.sub(r'(?i)([?&#](?:token|access_token|refresh_token|secret|signature|sig|key|'
                    r'authorization|auth|session|expires|policy|x-amz-[\w-]+)=)[^&#\s"<>]+',
                    r"\1<redacted>", result)
    return result
