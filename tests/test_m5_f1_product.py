import json
import sys
import threading
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

import pytest

from twitcasting_recorder import product
from twitcasting_recorder.api_client import LiveResult, LiveStatus, RequestBudget
from twitcasting_recorder.auth import AuthError, authorize_public, implicit_payload


def test_user_folders_are_separate_and_per_user(monkeypatch, tmp_path):
    monkeypatch.setattr(product, "os", type("OS", (), {"name": "nt"})())
    folders = iter((tmp_path / "中文 local", tmp_path / "動画 videos"))
    monkeypatch.setattr(product, "known_folder", lambda _: next(folders))
    data, recordings = product.user_paths()
    assert data == tmp_path / "中文 local/TwitCastingRecorder"
    assert recordings == tmp_path / "動画 videos/TwitCastingRecorder"


def test_public_config_accepts_only_public_id(monkeypatch, tmp_path):
    config = tmp_path / "public.json"
    monkeypatch.setattr(product, "PUBLIC_APP", config)
    config.write_text(json.dumps({"client_id": "public-id"}), encoding="utf-8")
    assert product.public_app_id() == "public-id"
    config.write_text(json.dumps({"client_id": "bad id"}), encoding="utf-8")
    assert product.public_app_id() == ""


def test_implicit_rejects_wrong_state_duplicates_and_missing_type():
    for fragment in ("access_token=example&token_type=bearer&state=wrong",
                     "access_token=a&access_token=b&token_type=bearer&state=right",
                     "access_token=a&state=right"):
        with pytest.raises(AuthError):
            implicit_payload(fragment, "right")
    token, expiry = implicit_payload("access_token=example&token_type=bearer&state=right&expires_in=60", "right")
    assert token == "example" and expiry


def test_local_fragment_relay_checks_origin_and_state():
    results, threads = [], []
    def browser(url):
        state = parse_qs(urlsplit(url).query)["state"][0]
        def relay():
            with urlopen("http://127.0.0.1:8765/callback", timeout=5) as page:
                results.append(page.headers["Content-Security-Policy"])
                assert b"history.replaceState" in page.read()
            body = urlencode(dict(access_token="test-token", token_type="bearer", state=state)).encode()
            request = Request("http://127.0.0.1:8765/callback", data=body,
                headers={"Origin": "http://127.0.0.1:8765", "Content-Type": "text/plain", "X-Local-Callback": "1"})
            with urlopen(request, timeout=5) as response:
                results.append(response.status)
        t = threading.Thread(target=relay)
        threads.append(t)
        t.start()
        return True
    assert authorize_public("test-public-id", open_browser=browser) == ("test-token", None)
    threads[0].join(timeout=5)
    assert "default-src 'none'" in results[0] and results[1] == 200


def test_budget_blocks_invalid_auth_until_new_credentials():
    budget = RequestBudget()
    calls = []
    def invalid():
        calls.append(1)
        return LiveResult(LiveStatus.ERROR, "", http_status=401)
    budget.run(invalid)
    assert budget.run(invalid).status == LiveStatus.ERROR
    assert calls == [1]


def test_budget_backs_off_on_rate_limit():
    budget = RequestBudget()
    budget.run(lambda: LiveResult(LiveStatus.UNKNOWN, "", http_status=429))
    assert budget.blocked_until > 0
    assert budget.run(lambda: pytest.fail("Rate limited request sent")).status == LiveStatus.UNKNOWN


def test_startup_command_quotes_exe_and_selects_background_options(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Program Files\Recorder\TwitCastingRecorder.exe")
    command = product.startup_command(hidden=True, monitor=True)
    assert command.startswith('"C:\\Program Files\\Recorder\\TwitCastingRecorder.exe"')
    assert "--background --hidden --auto-monitor" in command


def test_startup_registry_is_current_user_only(monkeypatch):
    from types import SimpleNamespace
    calls = []
    class Key:
        def __enter__(self): return self
        def __exit__(self, *args): return False
    fake = SimpleNamespace(HKEY_CURRENT_USER=1, KEY_SET_VALUE=2, REG_SZ=3,
        CreateKeyEx=lambda *args: calls.append(("key", args)) or Key(),
        SetValueEx=lambda *args: calls.append(("set", args)),
        DeleteValue=lambda *args: calls.append(("delete", args)))
    monkeypatch.setitem(sys.modules, "winreg", fake)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    product.set_startup(True, hidden=True, monitor=False)
    product.set_startup(False)
    assert calls[0][1][0] == fake.HKEY_CURRENT_USER
    assert calls[1][0] == "set" and "--hidden" in calls[1][1][-1]
    assert calls[-1][0] == "delete"
