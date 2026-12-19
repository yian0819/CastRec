"""OAuth authorization code flow and Windows current-user token protection."""
from __future__ import annotations

import ctypes
import json
import os
import secrets
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, build_opener

from twitcasting_recorder.api_client import _NoRedirect

CALLBACK = "http://127.0.0.1:8765/callback"
AUTHORIZE = "https://apiv2.twitcasting.tv/oauth2/authorize"
TOKEN = "https://apiv2.twitcasting.tv/oauth2/access_token"


class AuthError(ValueError):
    pass


def callback_code(path: str, state: str) -> str:
    parsed = urlsplit(path)
    params = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=8)
    if parsed.path != "/callback" or parsed.fragment or any(len(v) != 1 for v in params.values()):
        raise AuthError("Invalid callback")
    # The documented denial response may omit state. It never authorizes a token exchange.
    if params.get("result") == ["denied"] and "code" not in params:
        raise AuthError("Authorization denied")
    received = params.get("state", [""])[0]
    if not secrets.compare_digest(received, state):
        raise AuthError("Invalid callback state")
    code = params.get("code", [""])[0]
    if not code or len(code) > 2048 or "result" in params:
        raise AuthError("Invalid authorization code")
    return code


def exchange_code(code: str, client_id: str, client_secret: str, *, opener=None) -> tuple[str, int | None]:
    body = urlencode(dict(code=code, grant_type="authorization_code", client_id=client_id,
                          client_secret=client_secret, redirect_uri=CALLBACK)).encode()
    req = Request(TOKEN, data=body, headers={"Content-Type": "application/x-www-form-urlencoded",
                                              "Accept": "application/json"}, method="POST")
    try:
        with (opener or build_opener(_NoRedirect())).open(req, timeout=15) as response:
            payload = json.loads(response.read(65537))
        token = payload.get("access_token")
        if (payload.get("token_type", "").lower() != "bearer" or not isinstance(token, str)
                or not token or any(c.isspace() or ord(c) < 32 for c in token)):
            raise ValueError()
        seconds = payload.get("expires_in")
        expiry = int(time.time()) + seconds if type(seconds) is int and seconds > 0 else None
        return token, expiry
    except Exception:
        raise AuthError("Token exchange failed") from None


def authorize(client_id: str, client_secret: str, *, open_browser=webbrowser.open,
              cancel=None) -> tuple[str, int | None]:
    if not client_id or not client_secret:
        raise AuthError("Application credentials required")
    state = secrets.token_urlsafe(32)
    result = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            try:
                result.append(callback_code(self.path, state))
                status = 200
            except (ValueError, AuthError):
                status = 400
                # Invalid requests cannot end the authorization attempt.
                if urlsplit(self.path).query and "result=denied" in urlsplit(self.path).query:
                    result.append(None)
            self.send_response(status)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b"You may close this window." if status == 200 else b"Authorization not accepted.")

    try:
        server = HTTPServer(("127.0.0.1", 8765), Handler)
    except OSError:
        raise AuthError("Callback port 8765 is unavailable") from None
    with server:
        server.timeout = 0.5
        if not open_browser(AUTHORIZE + "?" + urlencode(
                dict(client_id=client_id, response_type="code", state=state))):
            raise AuthError("Could not open browser")
        deadline = time.monotonic() + 180
        while not result and time.monotonic() < deadline:
            if cancel is not None and cancel.is_set():
                raise AuthError("Authorization canceled")
            server.handle_request()
    if not result or result[0] is None:
        raise AuthError("Authorization denied or timed out")
    return exchange_code(result[0], client_id, client_secret)


class TokenVault:
    """DPAPI current-user protection. No plaintext fallback."""
    def __init__(self, data_dir: Path):
        self.path = data_dir / "auth" / "token.dpapi"

    @staticmethod
    def _crypt(data: bytes, protect: bool) -> bytes:
        if os.name != "nt":
            raise AuthError("Windows protected storage is unavailable")
        from ctypes import wintypes

        class Blob(ctypes.Structure):
            _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

        buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        source, target = Blob(len(data), buf), Blob()
        crypt = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
        fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                       ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
        fn.restype = wintypes.BOOL
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        kernel.LocalFree.restype = ctypes.c_void_p
        if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
            raise AuthError("Windows protected storage failed")
        try:
            return ctypes.string_at(target.data, target.size)
        finally:
            kernel.LocalFree(target.data)

    def save(self, token: str, expiry: int | None):
        encrypted = self._crypt(json.dumps([token, expiry]).encode(), True)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        from tempfile import mkstemp
        fd, name = mkstemp(dir=self.path.parent)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(encrypted)
            os.replace(name, self.path)
        finally:
            if os.path.exists(name):
                os.unlink(name)

    def load(self) -> tuple[str, int | None] | None:
        if not self.path.exists():
            return None
        try:
            token, expiry = json.loads(self._crypt(self.path.read_bytes(), False))
            if expiry is not None and expiry <= time.time():
                raise AuthError("Authorization expired")
            return token, expiry
        except (OSError, ValueError, TypeError):
            raise AuthError("Protected authorization could not be loaded or has expired") from None

    def clear(self):
        self.path.unlink(missing_ok=True)


def implicit_payload(fragment: str, state: str) -> tuple[str, int | None]:
    """Validate the browser's fragment before accepting a public-client token."""
    import re
    try:
        fields = parse_qs(fragment, keep_blank_values=True, strict_parsing=True, max_num_fields=8)
        if any(len(v) != 1 for v in fields.values()):
            raise ValueError()
        if fields.get("result") == ["denied"] and len(fields) == 1:
            raise AuthError("Authorization denied")
        if not secrets.compare_digest(fields.get("state", [""])[0], state):
            raise ValueError()
        token = fields.get("access_token", [""])[0]
        if (fields.get("token_type", [""])[0].lower() != "bearer" or
                not re.fullmatch(r"[A-Za-z0-9._~+/=-]{1,4096}", token)):
            raise ValueError()
        seconds = fields.get("expires_in", [""])[0]
        expiry = int(time.time()) + int(seconds) if seconds.isascii() and seconds.isdigit() and len(seconds) < 10 and int(seconds) > 0 else None
        return token, expiry
    except AuthError:
        raise
    except (ValueError, TypeError):
        raise AuthError("Invalid authorization response") from None


def authorize_public(client_id: str, *, open_browser=webbrowser.open, cancel=None):
    """Implicit grant: a same-origin local page relays the fragment in a POST body."""
    from twitcasting_recorder.product import PUBLIC_CALLBACK
    if not client_id:
        raise AuthError("Public application is not configured")
    state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    result = []
    origin = "http://127.0.0.1:8765"

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(3)

        def log_message(self, *_args):
            pass

        def reply(self, status, body, kind):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy",
                f"default-src 'none'; script-src 'nonce-{nonce}'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.headers.get("Host") != "127.0.0.1:8765" or self.path != "/callback":
                self.reply(404, b"Not found", "text/plain")
                return
            page = ("<!doctype html><meta charset=utf-8><title>TwitCasting</title>"
                    "<p id=m>Completing authorization...</p>"
                    f"<script nonce=\"{nonce}\">"
                    "const f=location.hash.slice(1);history.replaceState(null,'',location.pathname);"
                    "fetch('/callback',{method:'POST',headers:{'Content-Type':'text/plain',"
                    "'X-Local-Callback':'1'},body:f,cache:'no-store',credentials:'omit'})"
                    ".then(r=>{document.getElementById('m').textContent=r.ok?'You may close this window.':'Authorization failed.'})"
                    ".catch(()=>{document.getElementById('m').textContent='Authorization failed.'})</script>")
            self.reply(200, page.encode(), "text/html; charset=utf-8")

        def do_POST(self):
            if (result or self.path != "/callback" or self.headers.get("Host") != "127.0.0.1:8765"
                    or self.headers.get("Origin") != origin or self.headers.get("X-Local-Callback") != "1"
                    or self.headers.get("Content-Type") != "text/plain"):
                self.reply(403, b"Rejected", "text/plain")
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 8192:
                    raise ValueError()
                fragment = self.rfile.read(length).decode("ascii")
                parsed = implicit_payload(fragment, state)
            except AuthError as exc:
                if str(exc) == "Authorization denied":
                    result.append(False)
                    self.reply(200, b"Denied", "text/plain")
                    return
                self.reply(400, b"Rejected", "text/plain")
                return
            except (ValueError, UnicodeError, OSError):
                self.reply(400, b"Rejected", "text/plain")
                return
            result.append(parsed)
            self.reply(200, b"OK", "text/plain")

    try:
        server = HTTPServer(("127.0.0.1", 8765), Handler)
    except OSError:
        raise AuthError("Callback port 8765 is unavailable") from None
    with server:
        server.timeout = .5
        url = AUTHORIZE + "?" + urlencode(dict(client_id=client_id, response_type="token", state=state))
        if not open_browser(url):
            raise AuthError("Could not open browser")
        deadline = time.monotonic() + 180
        while not result and time.monotonic() < deadline:
            if cancel is not None and cancel.is_set():
                raise AuthError("Authorization canceled")
            server.handle_request()
    if not result or result[0] is False:
        raise AuthError("Authorization denied or timed out")
    return result[0]
