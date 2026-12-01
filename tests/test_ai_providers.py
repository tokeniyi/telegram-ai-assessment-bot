"""Provider SDK exception translation tests (all offline; no real API calls)."""

from types import SimpleNamespace

import pytest

from bot.ai.providers import AIUnavailable, AnthropicProvider, OpenAICompatibleProvider


class APIStatusError(Exception):
    def __init__(self, status_code=500, message="provider body must not leak"):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.body = {"error": {"type": "server_error", "code": "upstream_failure"}}
        self.request_id = "provider-req-123"


class AuthenticationError(APIStatusError):
    pass


class PermissionDeniedError(APIStatusError):
    pass


class NotFoundError(APIStatusError):
    pass


class RateLimitError(APIStatusError):
    pass


class APIConnectionError(Exception):
    pass


SDK = SimpleNamespace(
    APIStatusError=APIStatusError,
    AuthenticationError=AuthenticationError,
    PermissionDeniedError=PermissionDeniedError,
    NotFoundError=NotFoundError,
    RateLimitError=RateLimitError,
    APIConnectionError=APIConnectionError,
    BadRequestError=type("BadRequestError", (APIStatusError,), {}),
)


class RaisingStream:
    def __init__(self, error):
        self.error = error

    async def __aenter__(self):
        raise self.error

    async def __aexit__(self, *args):
        return False


def make_provider(provider_type, error):
    """Build adapters without invoking SDK constructors or opening a network connection."""
    if provider_type is AnthropicProvider:
        provider = object.__new__(AnthropicProvider)
        provider._sdk = SDK
        provider.model = "test-model"
        provider._client = SimpleNamespace(
            messages=SimpleNamespace(stream=lambda **kwargs: RaisingStream(error))
        )
        return provider

    provider = object.__new__(OpenAICompatibleProvider)
    provider._sdk = SDK
    provider.name = "test-compatible"
    provider.model = "test-model"
    provider._json_mode = True

    async def fail_create(*args, **kwargs):
        raise error

    provider._create = fail_create
    return provider


@pytest.mark.parametrize("provider_type", [AnthropicProvider, OpenAICompatibleProvider])
@pytest.mark.parametrize(
    ("error_type", "status", "safe_message"),
    [
        (AuthenticationError, 401, "rejected the API key"),
        (PermissionDeniedError, 403, "not allowed to use model"),
        (NotFoundError, 404, "was not found"),
        (RateLimitError, 429, "rate limiting"),
        (APIStatusError, 503, "HTTP error (503)"),
    ],
)
async def test_sdk_status_exceptions_are_translated_and_chained(
    provider_type, error_type, status, safe_message
):
    original = error_type(status_code=status)
    provider = make_provider(provider_type, original)

    with pytest.raises(AIUnavailable) as captured:
        if provider_type is AnthropicProvider:
            await provider._run("system", "user", "test-model")
        else:
            await provider._run("system", "user", "test-model")

    assert captured.value.__cause__ is original
    assert safe_message in str(captured.value)
    assert original.message not in str(captured.value)


@pytest.mark.parametrize("provider_type", [AnthropicProvider, OpenAICompatibleProvider])
async def test_connection_errors_are_translated_and_chained(provider_type):
    original = APIConnectionError("underlying network detail")
    provider = make_provider(provider_type, original)

    with pytest.raises(AIUnavailable) as captured:
        await provider._run("system", "user", "test-model")

    assert captured.value.__cause__ is original
    assert "Could not reach the AI provider" in str(captured.value)


def test_provider_error_metadata_classifies_rate_limit_and_request_id():
    from bot.ai.service import _provider_error_metadata

    original = RateLimitError(status_code=429)
    original.body = {"error": {"type": "rate_limit_error", "code": "rate_limit_exceeded"}}
    original.response = SimpleNamespace(headers={"retry-after": "2.5", "x-request-id": "header-id"})
    original.request_id = None
    error = AIUnavailable("temporarily rate limited")
    error.__cause__ = original

    fields = _provider_error_metadata(error)

    assert fields["error_category"] == "rate_limit"
    assert fields["exception_type"] == "RateLimitError"
    assert fields["http_status"] == 429
    assert fields["provider_error_type"] == "rate_limit_error"
    assert fields["provider_error_code"] == "rate_limit_exceeded"
    assert fields["provider_request_id"] == "header-id"
    assert fields["retry_after_seconds"] == 2.5


def test_quota_is_only_classified_when_provider_code_confirms_it():
    from bot.ai.service import _provider_error_metadata

    original = RateLimitError(status_code=429)
    original.body = {"error": {"code": "insufficient_quota"}}
    error = AIUnavailable("provider rejected request")
    error.__cause__ = original

    assert _provider_error_metadata(error)["error_category"] == "quota_exhausted"


def test_network_metadata_preserves_only_safe_cause_information():
    from bot.ai.service import _provider_error_metadata

    cause = OSError(101, "network is unreachable")
    original = APIConnectionError("sensitive URL and request details")
    original.__cause__ = cause
    error = AIUnavailable("could not reach provider")
    error.__cause__ = original

    fields = _provider_error_metadata(error)

    assert fields["error_category"] == "network"
    assert fields["exception_type"] == "APIConnectionError"
    assert fields["cause_type"] == "OSError"
    assert fields["cause_errno"] == 101
    assert "network is unreachable" not in str(fields)
    assert "sensitive URL" not in str(fields)
