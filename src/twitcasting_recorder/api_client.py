"""TwitCasting API v2 read client and conservative live-state mapping."""

from __future__ import annotations

import base64
import json
import socket
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener


API_BASE = "https://apiv2.twitcasting.tv"
REQUEST_TIMEOUT_SECONDS = 15


class LiveStatus(str, Enum):
    LIVE = "LIVE"
    OFFLINE = "OFFLINE"
    UNKNOWN = "UNKNOWN"
    ERROR = "ERROR"


@dataclass(frozen=True)
class ApiCredentials:
    client_id: str = field(default="", repr=False)
    client_secret: str = field(default="", repr=False)
    access_token: str = field(default="", repr=False)


@dataclass(frozen=True)
class StreamerProfile:
    user_id: str
    screen_id: str
    name: str
    image_url: str = ""
    is_live: bool | None = None


@dataclass(frozen=True)
class RateLimitInfo:
    limit: int | None = None
    remaining: int | None = None
    reset_epoch: int | None = None


@dataclass(frozen=True)
class LiveResult:
    status: LiveStatus
    screen_id: str
    broadcast_id: str | None = None
    message: str = ""
    http_status: int | None = None
    protected: bool = False
    rate_limit: RateLimitInfo | None = None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class RequestBudget:
    """Shared by profile lookups and monitoring; respect server reset without long sleeps."""
    def __init__(self):
        self.lock = threading.Lock()
        self.next_request = 0.0
        self.blocked_until = 0.0
        self.failures = 0
        self.auth_blocked = False

    def run(self, operation):
        with self.lock:
            now = time.monotonic()
            if self.auth_blocked:
                return LiveResult(LiveStatus.ERROR, "", message="Authentication must be renewed", http_status=401)
            if self.blocked_until > now:
                return LiveResult(LiveStatus.UNKNOWN, "", message="API rate limit reached", http_status=429)
            time.sleep(max(0, self.next_request - now))
            result = operation()
            if isinstance(result, LiveResult):
                if result.http_status == 429:
                    import random
                    self.failures = min(8, self.failures + 1)
                    self.blocked_until = max(self.blocked_until, time.monotonic() +
                        min(300, 2 ** self.failures) + random.uniform(0, 1))
                elif result.http_status == 401:
                    self.auth_blocked = True
            else:
                self.failures = 0
            self.next_request = time.monotonic() + 1.05
            return result

    def observe(self, rate):
        if rate and rate.remaining == 0 and rate.reset_epoch:
            self.blocked_until = max(self.blocked_until, time.monotonic() +
                                     max(0, rate.reset_epoch - time.time()))


class TwitCastingApiClient:
    def __init__(self, credentials: ApiCredentials, *, opener=None, timeout: int = REQUEST_TIMEOUT_SECONDS,
                 budget: RequestBudget | None = None):
        if not credentials.access_token and not (credentials.client_id and credentials.client_secret):
            raise ValueError("Client ID and Client Secret are required")
        if any(c.isspace() or ord(c) < 32 for c in credentials.access_token):
            raise ValueError("Invalid access token")
        self._credentials = credentials
        self._opener = opener or build_opener(_NoRedirect())
        self._timeout = timeout
        self._last_rate_limit: RateLimitInfo | None = None
        self._budget = budget
        self._operation_lock = threading.RLock()

    def profile(self, screen_id: str) -> StreamerProfile | LiveResult:
        with self._operation_lock:
            return self._profile(screen_id)

    def verify_credentials(self) -> StreamerProfile | LiveResult:
        with self._operation_lock:
            result = self._get_json("/verify_credentials")
            if isinstance(result, LiveResult):
                return result
            user = result.get("user")
            if (not isinstance(user, dict) or not isinstance(user.get("id"), str)
                    or not isinstance(user.get("screen_id"), str) or not isinstance(user.get("name"), str)):
                return LiveResult(LiveStatus.UNKNOWN, "", message="Invalid verification response")
            return StreamerProfile(user["id"], user["screen_id"], user["name"])

    def _profile(self, screen_id: str) -> StreamerProfile | LiveResult:
        from twitcasting_recorder.profiles import parse_identifier
        identifier = parse_identifier(screen_id)
        result = self._get_json(f"/users/{quote(identifier, safe='')}")
        if isinstance(result, LiveResult):
            return result
        user = result.get("user")
        if not isinstance(user, dict):
            return LiveResult(LiveStatus.UNKNOWN, identifier, message="Invalid profile response")
        uid, sid, name = user.get("id"), user.get("screen_id"), user.get("name")
        try:
            valid_sid = parse_identifier(sid)
        except (ValueError, TypeError):
            valid_sid = None
        if (not isinstance(uid, (str, int)) or isinstance(uid, bool) or not str(uid)
                or not valid_sid or not isinstance(name, str) or not name):
            return LiveResult(LiveStatus.UNKNOWN, identifier, message="Invalid profile response")
        return StreamerProfile(str(uid), valid_sid, name[:300],
                               user.get("image") if isinstance(user.get("image"), str) else "",
                               user.get("is_live") if type(user.get("is_live")) is bool else None)

    def inspect(self, screen_id: str) -> LiveResult:
        with self._operation_lock:
            return self._inspect(screen_id)

    def _inspect(self, screen_id: str) -> LiveResult:
        user_result = self._get_json(f"/users/{quote(screen_id, safe='')}")
        if isinstance(user_result, LiveResult):
            status = LiveStatus.ERROR if user_result.http_status == 404 else user_result.status
            return LiveResult(status, screen_id, message=user_result.message,
                              http_status=user_result.http_status, rate_limit=user_result.rate_limit)
        user = user_result.get("user") if isinstance(user_result, dict) else None
        if not isinstance(user, dict) or type(user.get("is_live")) is not bool:
            return LiveResult(LiveStatus.UNKNOWN, screen_id, message="Malformed or ambiguous user state response",
                              rate_limit=self._last_rate_limit)
        if user["is_live"] is False:
            return LiveResult(LiveStatus.OFFLINE, screen_id, message="API confirmed user.is_live=false",
                              rate_limit=self._last_rate_limit)
        if self._last_rate_limit and self._last_rate_limit.remaining == 0:
            return LiveResult(LiveStatus.UNKNOWN, screen_id, message="API request budget exhausted",
                              rate_limit=self._last_rate_limit)

        current_result = self._get_json(f"/users/{quote(screen_id, safe='')}/current_live")
        if isinstance(current_result, LiveResult):
            status = LiveStatus.UNKNOWN if current_result.http_status == 404 else current_result.status
            return LiveResult(status, screen_id, message=current_result.message,
                              http_status=current_result.http_status, rate_limit=current_result.rate_limit)
        movie = current_result.get("movie") if isinstance(current_result, dict) else None
        if not isinstance(movie, dict) or type(movie.get("is_live")) is not bool:
            return LiveResult(LiveStatus.UNKNOWN, screen_id, message="Malformed or ambiguous current_live response",
                              rate_limit=self._last_rate_limit)
        if movie["is_live"] is not True:
            return LiveResult(LiveStatus.UNKNOWN, screen_id,
                              message="current_live did not confirm movie.is_live=true",
                              rate_limit=self._last_rate_limit)
        movie_id = movie.get("id")
        if not isinstance(movie_id, (str, int)) or isinstance(movie_id, bool) or not str(movie_id):
            return LiveResult(LiveStatus.UNKNOWN, screen_id, message="current_live movie.id is missing or invalid",
                              rate_limit=self._last_rate_limit)
        protected = any(movie.get(flag) is True for flag in ("is_protected", "is_membership", "is_premier"))
        if protected:
            return LiveResult(LiveStatus.ERROR, screen_id, str(movie_id),
                              "Broadcast access is restricted; playback was not attempted", protected=True,
                              rate_limit=self._last_rate_limit)
        return LiveResult(LiveStatus.LIVE, screen_id, str(movie_id), "API confirmed a current live broadcast",
                          rate_limit=self._last_rate_limit)

    def _get_json(self, path: str) -> dict | LiveResult:
        if self._budget:
            def request():
                result = self._request_json(path)
                self._budget.observe(self._last_rate_limit)
                return result
            return self._budget.run(request)
        return self._request_json(path)

    def _request_json(self, path: str) -> dict | LiveResult:
        self._last_rate_limit = None
        credentials = f"{self._credentials.client_id}:{self._credentials.client_secret}".encode("utf-8")
        authorization = ("Bearer " + self._credentials.access_token if self._credentials.access_token
                         else "Basic " + base64.b64encode(credentials).decode("ascii"))
        request = Request(
            f"{API_BASE}{path}",
            headers={
                "Authorization": authorization,
                "X-Api-Version": "2.0",
                "Accept": "application/json",
            },
            method="GET",
        )
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                status = response.status
                body = response.read(4 * 1024 * 1024 + 1)
                headers = response.headers
        except HTTPError as exc:
            status = exc.code
            headers = exc.headers or {}
            self._last_rate_limit = self._read_rate_limit(headers)
            try:
                error_body = json.loads(exc.read(65537).decode("utf-8"))
                code = error_body.get("error", {}).get("code") if isinstance(error_body, dict) else None
            except (OSError, ValueError, UnicodeError, AttributeError):
                code = None
            finally:
                exc.close()
            if code == 2000 or status == 429:
                return LiveResult(LiveStatus.UNKNOWN, "", message="API rate limit reached",
                                  http_status=429, rate_limit=self._last_rate_limit)
            if code == 1000:
                return LiveResult(LiveStatus.ERROR, "", message="API authentication failed",
                                  http_status=401, rate_limit=self._last_rate_limit)
            if status == 404:
                return LiveResult(LiveStatus.UNKNOWN, "", "", "API returned HTTP 404", status,
                                  rate_limit=self._last_rate_limit)
            if status in (401, 403):
                return LiveResult(LiveStatus.ERROR, "", message=f"API authentication/permission error (HTTP {status})",
                                  http_status=status, rate_limit=self._last_rate_limit)
            return LiveResult(LiveStatus.ERROR if status < 500 else LiveStatus.UNKNOWN, "",
                              message=f"API request failed (HTTP {status})", http_status=status,
                              rate_limit=self._last_rate_limit)
        except (TimeoutError, socket.timeout):
            return LiveResult(LiveStatus.UNKNOWN, "", message="API request timed out")
        except URLError as exc:
            reason = exc.reason
            if isinstance(reason, (TimeoutError, socket.timeout)):
                return LiveResult(LiveStatus.UNKNOWN, "", message="API request timed out")
            return LiveResult(LiveStatus.UNKNOWN, "", message="API network error")
        except (OSError, HTTPException, ValueError):
            return LiveResult(LiveStatus.UNKNOWN, "", message="API transport error")

        self._last_rate_limit = self._read_rate_limit(headers)

        if len(body) > 4 * 1024 * 1024:
            return LiveResult(LiveStatus.UNKNOWN, "", message="API response too large")

        if not 200 <= status < 300:
            return LiveResult(LiveStatus.ERROR, "", message=f"Unexpected API HTTP status {status}",
                              http_status=status, rate_limit=self._last_rate_limit)
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return LiveResult(LiveStatus.UNKNOWN, "", message="API returned invalid JSON", http_status=status,
                              rate_limit=self._last_rate_limit)
        if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
            code = payload["error"].get("code")
            if code == 2000:
                return LiveResult(LiveStatus.UNKNOWN, "", message="API rate limit reached",
                                  http_status=429, rate_limit=self._last_rate_limit)
            if code == 1000:
                return LiveResult(LiveStatus.ERROR, "", message="API authentication failed",
                                  http_status=401, rate_limit=self._last_rate_limit)
            return LiveResult(LiveStatus.ERROR, "", message="API returned an error",
                              rate_limit=self._last_rate_limit)
        return payload if isinstance(payload, dict) else LiveResult(
            LiveStatus.UNKNOWN, "", message="API response must be a JSON object", http_status=status,
            rate_limit=self._last_rate_limit
        )

    @staticmethod
    def _read_rate_limit(headers) -> RateLimitInfo | None:
        values = {name.lower(): value for name, value in headers.items()
                  if name.lower().startswith("x-ratelimit-")}
        if not values:
            return None

        def number(header: str) -> int | None:
            try:
                value = int(values[header])
                return value if value >= 0 else None
            except (KeyError, TypeError, ValueError):
                return None

        return RateLimitInfo(number("x-ratelimit-limit"), number("x-ratelimit-remaining"),
                             number("x-ratelimit-reset"))
