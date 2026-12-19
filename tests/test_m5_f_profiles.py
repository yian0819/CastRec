import io
import json
import os
from pathlib import Path

import pytest

from twitcasting_recorder.api_client import (
    ApiCredentials, LiveResult, LiveStatus, StreamerProfile, TwitCastingApiClient,
)
from twitcasting_recorder.auth import AuthError, TokenVault, callback_code, exchange_code
from twitcasting_recorder.i18n import LANGUAGES, STRINGS, translate
from twitcasting_recorder.persistence import SQLiteStore
from twitcasting_recorder.profiles import AvatarCache, parse_identifier


@pytest.mark.parametrize(("raw", "expected"), [
    ("@sample_1", "sample_1"), ("https://twitcasting.tv/sample_1", "sample_1"),
    ("https://www.twitcasting.tv/c:123", "c:123"), ("c:123", "c:123"), ("123", "123"),
])
def test_identifiers(raw, expected):
    assert parse_identifier(raw) == expected


@pytest.mark.parametrize("raw", ["", "../x", "https://evil.example/a", "https://twitcasting.tv.evil/a",
                                 "https://user@twitcasting.tv/a", "https://twitcasting.tv/a/b",
                                 "https://twitcasting.tv/a?x=1", "a\nb", "a%2fb", "a"*101])
def test_invalid_identifiers(raw):
    with pytest.raises(ValueError):
        parse_identifier(raw)


class Response(io.BytesIO):
    status = 200
    headers = {}

    def __enter__(self):
        return self


class Opener:
    def __init__(self, payload):
        self.payload, self.requests = payload, []

    def open(self, request, timeout):
        self.requests.append(request)
        return Response(json.dumps(self.payload).encode())


def test_profile_and_bearer_are_separate_from_image_download():
    opener = Opener({"user": {"id": "12", "screen_id": "sample", "name": "春", "image": "https://x", "is_live": True}})
    client = TwitCastingApiClient(ApiCredentials(access_token="test-token"), opener=opener)
    profile = client.profile("@sample")
    assert profile == StreamerProfile("12", "sample", "春", "https://x", True)
    assert opener.requests[0].get_header("Authorization") == "Bearer test-token"
    assert opener.requests[0].full_url.endswith("/users/sample")
    opener.payload = {"user": {"id": "12", "screen_id": "../bad", "name": "bad"}}
    assert isinstance(client.profile("sample"), LiveResult)


def test_profile_sqlite_migration_and_identity(tmp_path):
    db = SQLiteStore(tmp_path)
    db.save_profile(StreamerProfile("12", "sample", "春", "https://example"))
    db.save_profile(StreamerProfile("12", "renamed", "春子"))
    assert set(db.list_profiles()) == {"renamed"}
    assert db.list_profiles()["renamed"]["user_id"] == "12"
    assert SQLiteStore(tmp_path).list_profiles()["renamed"]["name"] == "春子"


def test_avatar_rejects_unsafe_hosts_and_private_addresses(monkeypatch, tmp_path):
    monkeypatch.setattr("twitcasting_recorder.profiles.socket.getaddrinfo",
                        lambda *a, **kw: [(None, None, None, None, ("127.0.0.1", 443))])
    assert not AvatarCache.safe_url("https://moi.st/avatar")
    assert not AvatarCache.safe_url("https://moi.st.evil/avatar")
    assert AvatarCache(tmp_path).load("http://127.0.0.1/a") is None


def test_avatar_validates_caches_and_never_sends_credentials(monkeypatch, tmp_path):
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QImage, QColor
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor("blue"))
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buf, "PNG")
    png = bytes(buf.data())
    class Images:
        requests = []
        def open(self, request, timeout):
            self.requests.append(request)
            return io.BytesIO(png)
    monkeypatch.setattr(AvatarCache, "safe_url", staticmethod(lambda url: url.startswith("https://")))
    images = Images()
    cache = AvatarCache(tmp_path, opener=images)
    assert cache.load("http://moi.st/a.png") == png
    assert cache.load("https://moi.st/a.png") == png
    assert len(images.requests) == 1
    assert images.requests[0].get_header("Authorization") is None
    assert len(list((tmp_path / "cache" / "avatars").glob("*.img"))) == 1


def test_oauth_state_denial_and_exchange():
    assert callback_code("/callback?code=abc&state=xyz", "xyz") == "abc"
    for path in ("/callback?code=abc&state=no", "/callback?code=a&code=b&state=xyz",
                 "/callback?result=denied", "/other?code=a&state=xyz"):
        with pytest.raises(AuthError):
            callback_code(path, "xyz")
    opener = Opener({"token_type": "Bearer", "access_token": "test-token", "expires_in": 60})
    token, expiry = exchange_code("code", "id", "test-secret", opener=opener)
    assert token == "test-token" and expiry
    assert opener.requests[0].get_method() == "POST"
    assert "test-secret" not in repr(ApiCredentials("id", "test-secret"))


def test_oauth_failure_does_not_expose_secret():
    class Broken:
        def open(self, request, timeout):
            raise OSError("secret-test-value")
    with pytest.raises(AuthError, match="Token exchange failed") as exc:
        exchange_code("code", "id", "secret-test-value", opener=Broken())
    assert "secret-test-value" not in str(exc.value)
    with pytest.raises(AuthError):
        exchange_code("code", "id", "secret", opener=Opener(
            {"token_type": "Bearer", "access_token": "bad\nheader"}))


@pytest.mark.parametrize("denied", [False, True])
def test_oauth_callback_flow_without_network(monkeypatch, denied):
    import twitcasting_recorder.auth as auth
    from urllib.parse import parse_qs, urlsplit
    state = {}
    class Server:
        def __init__(self, address, handler):
            assert address == ("127.0.0.1", 8765)
            self.handler = handler
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def handle_request(self):
            handler = object.__new__(self.handler)
            handler.path = ("/callback?result=denied" if denied else
                            "/callback?code=ok&state=" + state["value"])
            handler.send_response = lambda *args: None
            handler.send_header = lambda *args: None
            handler.end_headers = lambda: None
            handler.wfile = io.BytesIO()
            handler.do_GET()
    def browser(url):
        state["value"] = parse_qs(urlsplit(url).query)["state"][0]
        return True
    monkeypatch.setattr(auth, "HTTPServer", Server)
    monkeypatch.setattr(auth, "exchange_code", lambda code, cid, secret: (code + "-token", 123))
    if denied:
        with pytest.raises(AuthError):
            auth.authorize("id", "secret", open_browser=browser)
    else:
        assert auth.authorize("id", "secret", open_browser=browser) == ("ok-token", 123)


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI")
def test_windows_protected_token(tmp_path):
    vault = TokenVault(tmp_path)
    vault.save("fake-token", None)
    assert b"fake-token" not in vault.path.read_bytes()
    assert vault.load() == ("fake-token", None)
    vault.save("fake-token", 1)
    with pytest.raises(AuthError):
        vault.load()
    vault.clear()
    assert vault.load() is None


def test_all_translations_have_three_values():
    assert set(LANGUAGES) == {"zh-CN", "ja-JP", "en-US"}
    for key, values in STRINGS.items():
        assert len(values) == 3 and all(values)
        for lang in LANGUAGES:
            assert translate(lang, key, n=2, date="2026-01-01", value="sample", status="OFFLINE", time="12:00")
