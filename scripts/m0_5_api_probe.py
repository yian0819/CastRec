"""Temporary, read-only M0.5 probe for TwitCasting application Basic auth.

Credentials are prompted at runtime and are never persisted or printed.
This script is not part of the recorder application.
"""

from __future__ import annotations

import base64
import getpass
import json
import re
import socket
import warnings
from dataclasses import dataclass
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener


API_BASE = "https://apiv2.twitcasting.tv"
TIMEOUT_SECONDS = 15
RATE_LIMIT_HEADER_PREFIX = "x-ratelimit-"
SCREEN_ID_PATTERN = re.compile(r"[A-Za-z0-9_]{1,100}\Z", re.ASCII)


@dataclass(frozen=True)
class ProbeResult:
    ok: bool
    state: str
    status_code: int | None


class NoRedirectHandler(HTTPRedirectHandler):
    """Do not forward Basic credentials to a redirect target."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def redact(text: str, secrets: tuple[str, ...]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[REDACTED]")
    return text


def is_valid_screen_id(screen_id: str) -> bool:
    """Accept account IDs made of ASCII letters, digits, and underscores."""
    return isinstance(screen_id, str) and SCREEN_ID_PATTERN.fullmatch(screen_id) is not None


def response_error_fields(body: bytes, secrets: tuple[str, ...]) -> tuple[str, str] | None:
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None

    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict):
        return None

    code = error.get("code")
    message = error.get("message")
    safe_code = redact(str(code), secrets) if code is not None else "unavailable"
    safe_message = redact(str(message), secrets) if message is not None else "unavailable"
    return safe_code, safe_message


def print_rate_limit_headers(headers, secrets: tuple[str, ...]) -> None:
    found = False
    for name, value in headers.items():
        if name.lower().startswith(RATE_LIMIT_HEADER_PREFIX):
            print(f"{name}: {redact(value, secrets)}")
            found = True
    if not found:
        print("X-RateLimit-* headers: not present")


def classify_http_error(status: int, error_fields: tuple[str, str] | None) -> str:
    code = error_fields[0] if error_fields else None
    if status == 401:
        return "HTTP 401: authentication rejected."
    if status == 403 and code == "2000":
        return "HTTP 403 / API error 2000: execution limit."
    if status == 403:
        return "HTTP 403: forbidden or permission restricted."
    if status == 429:
        return "HTTP 429: rate limited."
    return f"HTTP {status}: request failed."


def print_success_fields(endpoint: str, payload: object, secrets: tuple[str, ...]) -> tuple[bool, str]:
    if not isinstance(payload, dict):
        print("JSON fields: unexpected response shape")
        print("State: UNKNOWN")
        return False, "UNKNOWN"

    if endpoint == "user":
        user = payload.get("user")
        if not isinstance(user, dict):
            print("User fields: unavailable (missing user object)")
            print("State: UNKNOWN")
            return False, "UNKNOWN"

        fields = {
            key: user.get(key)
            for key in ("id", "screen_id", "name", "is_live", "last_movie_id")
            if key in user
        }
        serialized = json.dumps(fields, ensure_ascii=False, sort_keys=True)
        print("User fields: " + redact(serialized, secrets))

        if user.get("is_live") is True:
            print("State: LIVE (from user.is_live=true).")
            return True, "LIVE"
        if user.get("is_live") is False:
            print("State: OFFLINE (from user.is_live=false).")
            return True, "OFFLINE"

        print("State: UNKNOWN (user.is_live is missing or invalid).")
        return False, "UNKNOWN"

    movie = payload.get("movie")
    if not isinstance(movie, dict):
        print("Movie fields: unavailable (missing movie object)")
        print("State: UNKNOWN")
        return False, "UNKNOWN"

    fields = {
        key: movie.get(key)
        for key in ("id", "user_id", "is_live", "is_protected", "is_membership", "is_premier")
    }
    serialized = json.dumps(fields, ensure_ascii=False, sort_keys=True)
    print("Movie fields: " + redact(serialized, secrets))

    if movie.get("is_live") is True:
        print("State: LIVE (from movie.is_live=true).")
        return True, "LIVE"

    print("State: UNKNOWN (current_live response is not a confirmed live movie).")
    return False, "UNKNOWN"


def request_endpoint(
    opener,
    path: str,
    endpoint: str,
    authorization: str,
    secrets: tuple[str, ...],
) -> ProbeResult:
    request = Request(
        f"{API_BASE}{path}",
        headers={
            "Authorization": authorization,
            "X-Api-Version": "2.0",
            "Accept": "application/json",
        },
        method="GET",
    )
    print(f"\nGET {path}")

    try:
        with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            status = response.status
            body = response.read()
            headers = response.headers
    except HTTPError as exc:
        status = exc.code
        try:
            body = exc.read()
        except OSError:
            body = b""
        headers = exc.headers or {}
        print(f"HTTP status: {status}")
        print_rate_limit_headers(headers, secrets)
        error_fields = response_error_fields(body, secrets)
        print(classify_http_error(status, error_fields))
        if error_fields:
            print(f"API error code: {error_fields[0]}")
            print(f"API error message: {error_fields[1]}")
        else:
            print("API error details: no recognized JSON error object")
        print(f"State: UNKNOWN (HTTP {status} is not interpreted as OFFLINE).")
        return ProbeResult(False, "UNKNOWN", status)
    except (TimeoutError, socket.timeout):
        print("Timeout: request did not complete; state is UNKNOWN, not OFFLINE.")
        return ProbeResult(False, "UNKNOWN", None)
    except URLError as exc:
        reason = exc.reason
        if isinstance(reason, (TimeoutError, socket.timeout)):
            print("Timeout: request did not complete; state is UNKNOWN, not OFFLINE.")
        else:
            detail = redact(str(reason), secrets)
            print(f"Network error: {detail}; state is UNKNOWN, not OFFLINE.")
        return ProbeResult(False, "UNKNOWN", None)
    except OSError as exc:
        detail = redact(str(exc), secrets)
        print(f"Network error: {detail}; state is UNKNOWN, not OFFLINE.")
        return ProbeResult(False, "UNKNOWN", None)
    except HTTPException as exc:
        detail = redact(str(exc), secrets)
        print(f"Network protocol error: {detail}; state is UNKNOWN, not OFFLINE.")
        return ProbeResult(False, "UNKNOWN", None)

    print(f"HTTP status: {status}")
    print_rate_limit_headers(headers, secrets)
    if not 200 <= status < 300:
        print(f"HTTP {status}: request failed.")
        print(f"State: UNKNOWN (HTTP {status} is not interpreted as OFFLINE).")
        return ProbeResult(False, "UNKNOWN", status)

    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        print("Response error: successful status but invalid JSON.")
        print("State: UNKNOWN")
        return ProbeResult(False, "UNKNOWN", status)

    valid, state = print_success_fields(endpoint, payload, secrets)
    return ProbeResult(valid, state, status)


def probe_screen_id(opener, screen_id: str, authorization: str, secrets: tuple[str, ...]) -> ProbeResult:
    if not is_valid_screen_id(screen_id):
        print("Invalid screen_id: use 1-100 ASCII letters, digits, or underscores.")
        return ProbeResult(False, "UNKNOWN", None)

    encoded_screen_id = quote(screen_id, safe="")
    user_path = f"/users/{encoded_screen_id}"
    user_result = request_endpoint(opener, user_path, "user", authorization, secrets)

    if user_result.state == "OFFLINE":
        print("current_live was not requested because the user endpoint confirmed OFFLINE.")
        return user_result
    if user_result.state != "LIVE":
        print("current_live was not requested because LIVE was not confirmed.")
        return ProbeResult(False, "UNKNOWN", user_result.status_code)

    live_path = f"{user_path}/current_live"
    return request_endpoint(opener, live_path, "current_live", authorization, secrets)


def main() -> int:
    print("TwitCasting API v2 application-auth probe (read-only)")
    print("Only GET requests will be sent. Credentials and Authorization will not be printed.")

    try:
        screen_id = input("TwitCasting screen_id: ").strip()
        if not is_valid_screen_id(screen_id):
            print("Invalid screen_id: use 1-100 ASCII letters, digits, or underscores; no request was sent.")
            return 2

        client_id = input("Client ID: ").strip()
        if not client_id:
            print("Client ID is required; no request was sent.")
            return 2

        with warnings.catch_warnings():
            # Abort before getpass falls back to an input method that may echo the secret.
            warnings.simplefilter("error", getpass.GetPassWarning)
            client_secret = getpass.getpass("Client Secret (hidden): ")
        if not client_secret:
            print("Client Secret is required; no request was sent.")
            return 2
    except getpass.GetPassWarning:
        print("Hidden secret input is unavailable; exiting without sending a request.")
        return 2
    except (EOFError, KeyboardInterrupt):
        print("Input cancelled; no request was sent.")
        return 2

    raw_credentials = f"{client_id}:{client_secret}"
    encoded_credentials = base64.b64encode(raw_credentials.encode("utf-8")).decode("ascii")
    authorization = f"Basic {encoded_credentials}"
    redactions = (client_id, client_secret, raw_credentials, encoded_credentials, authorization)

    try:
        opener = build_opener(NoRedirectHandler())
        result = probe_screen_id(opener, screen_id, authorization, redactions)
    finally:
        # Drop local references; Python does not guarantee overwriting string memory.
        del authorization, encoded_credentials, raw_credentials, redactions, client_secret, client_id

    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
