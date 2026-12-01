"""Provider SDK exception translation tests (all offline; no real API calls)."""

from types import SimpleNamespace

import pytest

from bot.ai.providers import AIError, AIUnavailable, AnthropicProvider, OpenAICompatibleProvider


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



@pytest.mark.parametrize(
    ("error_type", "body", "expected"),
    [
        (NotFoundError, {"error": {"code": "model_not_found"}}, "model_not_found"),
        (NotFoundError, {"error": {"type": "model_not_found_error"}}, "model_not_found"),
        (NotFoundError, {"error": {"code": "endpoint_not_found"}}, "provider_endpoint_error"),
        (NotFoundError, None, "provider_http_error"),
        (APIStatusError, {"error": {"code": "model_not_found"}}, "model_not_found"),
        (APIStatusError, None, "provider_http_error"),
    ],
)
def test_404_classification_requires_explicit_model_or_endpoint_evidence(error_type, body, expected):
    from bot.ai.service import _provider_error_metadata

    original = error_type(status_code=404)
    original.body = body
    error = AIUnavailable("provider returned a not-found response")
    error.__cause__ = original

    assert _provider_error_metadata(error)["error_category"] == expected


@pytest.mark.parametrize(
    ("error_type", "status", "expected"),
    [
        (AuthenticationError, 401, "authentication"),
        (PermissionDeniedError, 403, "permission_denied"),
        (RateLimitError, 429, "rate_limit"),
        (APIStatusError, 503, "provider_http_error"),
    ],
)
def test_known_status_categories_are_preserved(error_type, status, expected):
    from bot.ai.service import _provider_error_metadata

    original = error_type(status_code=status)
    error = AIUnavailable("provider returned an HTTP response")
    error.__cause__ = original

    fields = _provider_error_metadata(error)
    assert fields["error_category"] == expected
    assert fields["http_status"] == status


def test_missing_provider_metadata_is_omitted_without_crashing():
    from bot.ai.service import _provider_error_metadata

    original = NotFoundError(status_code=404)
    original.body = None
    original.response = None
    original.request_id = None
    error = AIUnavailable("provider returned a not-found response")
    error.__cause__ = original

    fields = _provider_error_metadata(error)
    assert fields["error_category"] == "provider_http_error"
    assert fields["http_status"] == 404
    assert "provider_error_code" not in fields
    assert "provider_error_type" not in fields
    assert "provider_request_id" not in fields
    assert "retry_after_seconds" not in fields


def test_malformed_retry_after_is_omitted():
    from bot.ai.service import _provider_error_metadata

    original = RateLimitError(status_code=429)
    original.response = SimpleNamespace(headers={"retry-after": "not-a-delay"})
    error = AIUnavailable("provider rate limited the request")
    error.__cause__ = original

    assert "retry_after_seconds" not in _provider_error_metadata(error)


@pytest.mark.parametrize("provider_type", [AnthropicProvider, OpenAICompatibleProvider])
async def test_empty_provider_response_is_classified_as_ai_response_error(provider_type):
    if provider_type is AnthropicProvider:
        class EmptyMessageStream:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def get_final_message(self):
                return SimpleNamespace(stop_reason="end_turn", content=[])

        provider = object.__new__(AnthropicProvider)
        provider._sdk = SDK
        provider.model = "test-model"
        provider._client = SimpleNamespace(
            messages=SimpleNamespace(stream=lambda **kwargs: EmptyMessageStream())
        )
        assert await provider._run("system", "user", "test-model") == ""
    else:
        provider = make_provider(OpenAICompatibleProvider, None)

        async def empty_create(*args, **kwargs):
            return SimpleNamespace(choices=[])

        provider._create = empty_create
        with pytest.raises(AIError, match="empty response"):
            await provider._run("system", "user", "test-model")
