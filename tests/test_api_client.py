import io
import json
from email.message import Message
from urllib.error import HTTPError, URLError

import pytest

from twitcasting_recorder.api_client import (
    API_BASE,
    ApiCredentials,
    LiveStatus,
    TwitCastingApiClient,
)


class FakeResponse:
    status = 200

    def __init__(self, payload, headers=None):
        self.payload = json.dumps(payload).encode()
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size=-1):
        return self.payload if size < 0 else self.payload[:size]


class FakeOpener:
    def __init__(self, results):
        self.results = iter(results)
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        result = next(self.results)
        if isinstance(result, BaseException):
            raise result
        if isinstance(result, FakeResponse):
            return result
        return FakeResponse(result)


def http_error(status, payload=None):
    headers = Message()
    body = json.dumps(payload or {}).encode()
    return HTTPError(API_BASE + "/test", status, "test", headers, io.BytesIO(body))


def test_documented_403_rate_limit_backs_off():
    from twitcasting_recorder.api_client import RequestBudget
    budget = RequestBudget()
    opener = FakeOpener([http_error(403, {"error": {"code": 2000}})])
    api = TwitCastingApiClient(ApiCredentials(access_token="test-token"), opener=opener, budget=budget)
    assert api.inspect("example").http_status == 429
    assert api.inspect("example").status == LiveStatus.UNKNOWN
    assert len(opener.requests) == 1 and budget.blocked_until > 0


def client(results):
    opener = FakeOpener(results)
    return TwitCastingApiClient(ApiCredentials("client-id", "secret-value"), opener=opener), opener


def live_user(value=True):
    return {"user": {"is_live": value}}


def current_live(**movie):
    return {"movie": {"id": "12345", "is_live": True, **movie}}


def test_live_requires_both_documented_responses_and_has_canonical_id():
    api, opener = client([live_user(), current_live()])

    result = api.inspect("example_user")

    assert result.status == LiveStatus.LIVE
    assert result.broadcast_id == "12345"
    assert [r.full_url for r, _ in opener.requests] == [
        API_BASE + "/users/example_user",
        API_BASE + "/users/example_user/current_live",
    ]
    assert all(r.get_method() == "GET" and t == 15 for r, t in opener.requests)
    assert opener.requests[0][0].get_header("Authorization").startswith("Basic ")
    assert opener.requests[0][0].get_header("X-api-version") == "2.0"
    assert opener.requests[0][0].get_header("Accept") == "application/json"


def test_offline_does_not_request_current_live():
    api, opener = client([live_user(False)])

    result = api.inspect("example_user")

    assert result.status == LiveStatus.OFFLINE
    assert len(opener.requests) == 1
    assert opener.requests[0][0].full_url.endswith("/users/example_user")


@pytest.mark.parametrize("user_payload", [{"user": {}}, {"user": {"is_live": "false"}}, {}])
def test_malformed_user_state_is_unknown_and_skips_current_live(user_payload):
    api, opener = client([user_payload])

    result = api.inspect("example_user")

    assert result.status == LiveStatus.UNKNOWN
    assert len(opener.requests) == 1


def test_current_live_404_is_unknown_not_offline():
    api, opener = client([live_user(), http_error(404)])

    result = api.inspect("example_user")

    assert result.status == LiveStatus.UNKNOWN
    assert result.http_status == 404
    assert len(opener.requests) == 2


def test_user_not_found_is_error_and_does_not_query_current_live():
    api, opener = client([http_error(404)])

    result = api.inspect("missing_user")

    assert result.status == LiveStatus.ERROR
    assert result.http_status == 404
    assert len(opener.requests) == 1


@pytest.mark.parametrize("status", [401, 403, 429, 500])
def test_http_errors_never_become_offline_or_live(status):
    api, opener = client([http_error(status)])

    result = api.inspect("example_user")

    assert result.status in (LiveStatus.ERROR, LiveStatus.UNKNOWN)
    assert result.status not in (LiveStatus.LIVE, LiveStatus.OFFLINE)
    assert result.http_status == status
    assert len(opener.requests) == 1


def test_timeout_and_network_errors_are_unknown():
    for error in (TimeoutError(), URLError("offline")):
        api, opener = client([error])
        result = api.inspect("example_user")
        assert result.status == LiveStatus.UNKNOWN
        assert len(opener.requests) == 1


@pytest.mark.parametrize("payload", [{"movie": {"id": "123", "is_live": False}},
                                     {"movie": {"id": "123"}},
                                     {"movie": {"is_live": True}},
                                     {"movie": {"id": "123", "is_live": "true"}}])
def test_unverified_or_ambiguous_current_live_payload_is_unknown(payload):
    api, _ = client([live_user(), payload])

    result = api.inspect("example_user")

    assert result.status == LiveStatus.UNKNOWN
    assert not result.broadcast_id or result.status != LiveStatus.LIVE


def test_restricted_flags_block_playback():
    api, opener = client([live_user(), current_live(is_protected=True)])

    result = api.inspect("example_user")

    assert result.status == LiveStatus.ERROR
    assert result.protected is True
    assert "restricted" in result.message
    assert len(opener.requests) == 2


def test_credentials_are_not_in_repr_or_http_error_details():
    secret = "unique-test-secret-value"
    credentials = ApiCredentials("test-client-id", secret)
    opener = FakeOpener([http_error(401, {"error": {"message": secret}})])
    api = TwitCastingApiClient(credentials, opener=opener)

    result = api.inspect("example_user")

    assert secret not in repr(credentials)
    assert secret not in repr(result)
    assert secret not in str(result)
    assert result.status == LiveStatus.ERROR


def test_rate_limit_headers_are_parsed_and_exhausted_budget_skips_current_live():
    api_opener = FakeOpener([FakeResponse(
        {"user": {"is_live": True}},
        {"X-RateLimit-Limit": "60", "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1800000000"},
    )])
    api = TwitCastingApiClient(ApiCredentials("id", "secret"), opener=api_opener)

    result = api.inspect("example_user")

    assert result.status == LiveStatus.UNKNOWN
    assert result.rate_limit.remaining == 0
    assert result.rate_limit.limit == 60
    assert result.rate_limit.reset_epoch == 1800000000
    assert len(api_opener.requests) == 1
