import base64
import importlib.util
import io
import json
import socket
import sys
import warnings
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError, URLError

import pytest


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "m0_5_api_probe.py"
SPEC = importlib.util.spec_from_file_location("m0_5_api_probe_under_test", SCRIPT_PATH)
probe = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = probe
SPEC.loader.exec_module(probe)


class FakeResponse:
    def __init__(self, payload, status=200, headers=None):
        self.status = status
        self.headers = headers or {"X-RateLimit-Remaining": "59"}
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False


class FakeOpener:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def json_http_error(status, payload=None):
    headers = Message()
    headers["X-RateLimit-Remaining"] = "58"
    body = json.dumps(payload or {"error": {"code": status, "message": "test error"}}).encode()
    return HTTPError("https://apiv2-doc.twitcasting.tv/test", status, "test error", headers, io.BytesIO(body))


def credentials():
    client_id = "test-client"
    client_secret = "secret-must-not-appear"
    raw = f"{client_id}:{client_secret}"
    encoded = base64.b64encode(raw.encode()).decode("ascii")
    authorization = f"Basic {encoded}"
    redactions = (client_id, client_secret, raw, encoded, authorization)
    return authorization, redactions, client_secret


def live_user_response():
    return FakeResponse({"user": {"id": "123", "screen_id": "test_user", "name": "Test", "is_live": True}})


def test_live_user_queries_current_live_and_prints_required_movie_fields(capsys):
    authorization, redactions, secret = credentials()
    opener = FakeOpener(
        [
            live_user_response(),
            FakeResponse({"movie": {"id": "98765", "user_id": "123", "is_live": True,
                                     "is_protected": False, "is_membership": False,
                                     "is_premier": False, "title": "not needed"}}),
        ]
    )

    result = probe.probe_screen_id(opener, "test_user", authorization, redactions)

    assert result.ok is True
    assert result.state == "LIVE"
    assert [request.full_url for request, _ in opener.requests] == [
        "https://apiv2.twitcasting.tv/users/test_user",
        "https://apiv2.twitcasting.tv/users/test_user/current_live",
    ]
    for request, timeout in opener.requests:
        assert request.get_method() == "GET"
        assert request.get_header("Authorization") == authorization
        assert request.get_header("X-api-version") == "2.0"
        assert request.get_header("Accept") == "application/json"
        assert timeout == probe.TIMEOUT_SECONDS

    output = capsys.readouterr().out
    assert '"id": "98765"' in output
    assert '"is_live": true' in output
    assert "not needed" not in output
    assert secret not in output
    assert authorization not in output


def test_offline_user_does_not_query_current_live(capsys):
    authorization, redactions, _ = credentials()
    opener = FakeOpener([FakeResponse({"user": {"screen_id": "test_user", "is_live": False}})])

    result = probe.probe_screen_id(opener, "test_user", authorization, redactions)

    assert result.ok is True
    assert result.state == "OFFLINE"
    assert len(opener.requests) == 1
    output = capsys.readouterr().out
    assert "State: OFFLINE" in output
    assert "current_live was not requested" in output


@pytest.mark.parametrize(
    "screen_id",
    ["", "bad/name", "bad\\name", "has space", "line\nbreak", "tab\tvalue", "a" * 101, "user?query=1"],
)
def test_invalid_screen_id_sends_no_http_request(screen_id, capsys):
    authorization, redactions, _ = credentials()
    opener = FakeOpener([])

    result = probe.probe_screen_id(opener, screen_id, authorization, redactions)

    assert result.ok is False
    assert result.state == "UNKNOWN"
    assert opener.requests == []
    assert "Invalid screen_id" in capsys.readouterr().out


def test_valid_screen_id_characters_and_maximum_length_are_accepted():
    assert probe.is_valid_screen_id("demo_channel") is True
    assert probe.is_valid_screen_id("Abc_123") is True
    assert probe.is_valid_screen_id("a" * 100) is True
    assert probe.is_valid_screen_id("a" * 101) is False


def test_user_is_live_missing_or_not_boolean_is_unknown_and_skips_current_live(capsys):
    authorization, redactions, _ = credentials()
    payloads = [
        {"user": {"screen_id": "test_user"}},
        {"user": {"screen_id": "test_user", "is_live": "true"}},
        {"user": {"screen_id": "test_user", "is_live": 1}},
    ]

    for payload in payloads:
        opener = FakeOpener([FakeResponse(payload)])
        result = probe.probe_screen_id(opener, "test_user", authorization, redactions)
        output = capsys.readouterr().out

        assert result.ok is False
        assert result.state == "UNKNOWN"
        assert len(opener.requests) == 1
        assert "State: UNKNOWN" in output
        assert "current_live was not requested" in output


def test_current_live_is_live_false_remains_unknown(capsys):
    authorization, redactions, _ = credentials()
    opener = FakeOpener(
        [
            live_user_response(),
            FakeResponse({"movie": {"id": "98765", "user_id": "123", "is_live": False}}),
        ]
    )

    result = probe.probe_screen_id(opener, "test_user", authorization, redactions)

    assert result.ok is False
    assert result.state == "UNKNOWN"
    assert result.status_code == 200
    assert len(opener.requests) == 2
    output = capsys.readouterr().out
    assert '"is_live": false' in output
    assert "State: UNKNOWN" in output
    assert "State: OFFLINE" not in output


def test_current_live_404_is_reported_but_not_classified_offline(capsys):
    authorization, redactions, _ = credentials()
    opener = FakeOpener([live_user_response(), json_http_error(404)])

    result = probe.probe_screen_id(opener, "test_user", authorization, redactions)

    assert result.ok is False
    assert result.state == "UNKNOWN"
    assert result.status_code == 404
    output = capsys.readouterr().out
    assert "HTTP status: 404" in output
    assert "State: UNKNOWN (HTTP 404 is not interpreted as OFFLINE)." in output
    assert "State: OFFLINE" not in output


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, "authentication rejected"),
        (403, "forbidden or permission restricted"),
        (429, "rate limited"),
    ],
)
def test_auth_permission_and_rate_limit_errors_are_unknown(status, expected, capsys):
    authorization, redactions, _ = credentials()
    opener = FakeOpener([json_http_error(status)])

    result = probe.probe_screen_id(opener, "test_user", authorization, redactions)

    assert result.ok is False
    assert result.state == "UNKNOWN"
    assert result.status_code == status
    assert len(opener.requests) == 1
    output = capsys.readouterr().out
    assert expected in output
    assert "State: UNKNOWN" in output
    assert "State: OFFLINE" not in output


def test_network_error_is_unknown_and_skips_current_live(capsys):
    authorization, redactions, _ = credentials()
    opener = FakeOpener([URLError("simulated DNS failure")])

    result = probe.probe_screen_id(opener, "test_user", authorization, redactions)

    assert result.ok is False
    assert result.state == "UNKNOWN"
    assert result.status_code is None
    assert len(opener.requests) == 1
    output = capsys.readouterr().out
    assert "Network error: simulated DNS failure" in output
    assert "current_live was not requested" in output
    assert "State: OFFLINE" not in output


def test_timeout_is_unknown_and_skips_current_live(capsys):
    authorization, redactions, _ = credentials()
    opener = FakeOpener([URLError(socket.timeout("simulated timeout"))])

    result = probe.probe_screen_id(opener, "test_user", authorization, redactions)

    assert result.ok is False
    assert result.state == "UNKNOWN"
    assert result.status_code is None
    assert len(opener.requests) == 1
    output = capsys.readouterr().out
    assert "Timeout: request did not complete" in output
    assert "current_live was not requested" in output
    assert "State: OFFLINE" not in output


def test_exception_and_api_error_message_redact_test_secret(capsys):
    authorization, redactions, secret = credentials()
    opener = FakeOpener([URLError(f"simulated failure containing {secret}")])

    result = probe.probe_screen_id(opener, "test_user", authorization, redactions)

    assert result.state == "UNKNOWN"
    network_output = capsys.readouterr().out
    assert secret not in network_output
    assert "[REDACTED]" in network_output

    api_error = json_http_error(403, {"error": {"code": 403, "message": f"denied: {secret}"}})
    opener = FakeOpener([api_error])
    result = probe.probe_screen_id(opener, "test_user", authorization, redactions)

    assert result.state == "UNKNOWN"
    api_output = capsys.readouterr().out
    assert secret not in api_output
    assert f"API error message: denied: [REDACTED]" in api_output


def test_main_prompts_screen_id_and_uses_hidden_secret_input(monkeypatch, capsys):
    entered = iter(("chosen_screen", "test-client"))
    secret_prompts = []
    opener = FakeOpener([FakeResponse({"user": {"screen_id": "chosen_screen", "is_live": False}})])
    monkeypatch.setattr("builtins.input", lambda prompt: next(entered))
    monkeypatch.setattr(
        probe.getpass,
        "getpass",
        lambda prompt: secret_prompts.append(prompt) or "secret-must-not-appear",
    )
    monkeypatch.setattr(probe, "build_opener", lambda handler: opener)

    result = probe.main()

    assert result == 0
    assert secret_prompts == ["Client Secret (hidden): "]
    assert opener.requests[0][0].full_url.endswith("/users/chosen_screen")
    assert "secret-must-not-appear" not in capsys.readouterr().out


def test_main_aborts_if_hidden_secret_input_would_fall_back(monkeypatch, capsys):
    entered = iter(("chosen_screen", "test-client"))
    opener_calls = []

    def unsafe_getpass(prompt):
        warnings.warn("echo fallback", probe.getpass.GetPassWarning)
        return "must-not-be-read"

    monkeypatch.setattr("builtins.input", lambda prompt: next(entered))
    monkeypatch.setattr(probe.getpass, "getpass", unsafe_getpass)
    monkeypatch.setattr(probe, "build_opener", lambda handler: opener_calls.append(handler))

    result = probe.main()

    assert result == 2
    assert opener_calls == []
    assert "Hidden secret input is unavailable" in capsys.readouterr().out
