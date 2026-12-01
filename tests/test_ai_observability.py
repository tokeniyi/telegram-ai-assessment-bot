"""Structured AI request lifecycle, correlation and privacy regression tests."""

import logging

import pytest

from bot.ai.providers import AIError, AIUnavailable
from bot.ai.service import AssessmentAI
from bot.logs import JsonFormatter


class ReplyProvider:
    name = "kilo"
    model = "kilo-auto/free"

    def __init__(self, replies):
        self.replies = list(replies)

    async def complete(self, system, user):
        value = self.replies.pop(0)
        if isinstance(value, BaseException):
            raise value
        return value


class Observer:
    def __init__(self):
        self.successes = 0
        self.failures = []

    async def ai_succeeded(self):
        self.successes += 1

    async def ai_unavailable(self, error):
        self.failures.append(error)


def records_for(caplog, event_name):
    return [record for record in caplog.records if getattr(record, "event", None) == event_name]


async def test_success_event_is_info_level_and_contains_safe_context(caplog):
    caplog.set_level(logging.DEBUG, logger="bot.ai.service")
    ai = AssessmentAI(ReplyProvider(['{"ok": true}']), 5, 30)

    assert await ai._json_call("system", "prompt", lambda payload: payload, kind="chat") == {"ok": True}

    (started,) = records_for(caplog, "ai.request.started")
    (succeeded,) = records_for(caplog, "ai.request.succeeded")
    assert started.fields["request_id"] == succeeded.fields["request_id"]
    assert succeeded.levelno == logging.INFO
    assert succeeded.fields["provider"] == "kilo"
    assert succeeded.fields["model"] == "kilo-auto/free"
    assert succeeded.fields["operation"] == "chat"
    assert succeeded.fields["attempt"] == 1
    assert succeeded.fields["response_length"] > 0
    assert succeeded.fields["duration_seconds"] >= 0


async def test_malformed_response_retry_keeps_one_request_id_and_never_logs_reply(caplog):
    caplog.set_level(logging.DEBUG, logger="bot.ai.service")
    secret_reply = "PRIVATE_MODEL_RESPONSE_SENTINEL_REFERENCE_ANSWER"
    ai = AssessmentAI(ReplyProvider([secret_reply, '{"ok": true}']), 5, 30)

    assert await ai._json_call("private prompt", "student content", lambda payload: payload,
                               kind="generate") == {"ok": True}

    invalid = records_for(caplog, "ai.response.invalid")
    retry = records_for(caplog, "ai.request.retry")
    succeeded = records_for(caplog, "ai.request.succeeded")
    assert len(invalid) == 1 and len(retry) == 1 and len(succeeded) == 2
    assert [record.fields["attempt"] for record in succeeded] == [1, 2]
    request_ids = {
        invalid[0].fields["request_id"],
        retry[0].fields["request_id"],
        *[record.fields["request_id"] for record in succeeded],
    }
    assert len(request_ids) == 1
    assert invalid[0].fields["attempt"] == 1
    assert invalid[0].fields["response_length"] == len(secret_reply)
    assert retry[0].fields["attempt"] == 2
    assert secret_reply not in caplog.text
    assert "private prompt" not in caplog.text
    assert "student content" not in caplog.text


async def test_two_invalid_responses_raise_correlated_aierror_without_content_leak(caplog):
    caplog.set_level(logging.DEBUG, logger="bot.ai.service")
    sentinel = "DO_NOT_LOG_THIS_MODEL_OUTPUT"
    ai = AssessmentAI(ReplyProvider([sentinel, sentinel]), 5, 30)

    with pytest.raises(AIError) as captured:
        await ai._json_call("system prompt", "user prompt", lambda payload: payload, kind="grade")

    assert captured.value.request_id
    assert captured.value.error_category == "invalid_response"
    invalid = records_for(caplog, "ai.response.invalid")
    retry = records_for(caplog, "ai.request.retry")
    failed = records_for(caplog, "ai.request.failed")
    assert [record.fields["attempt"] for record in invalid] == [1, 2]
    assert len(retry) == 1 and len(failed) == 1
    assert failed[0].fields["request_id"] == captured.value.request_id
    assert failed[0].fields["error_category"] == "invalid_response"
    assert sentinel not in caplog.text
    assert "system prompt" not in caplog.text
    assert "user prompt" not in caplog.text


class RateLimitError(Exception):
    def __init__(self):
        super().__init__("provider response must not be copied into logs")
        self.status_code = 429
        self.body = {"error": {"type": "rate_limit_error", "code": "rate_limit_exceeded"}}
        self.request_id = "provider-req-456"
        self.response = type("Response", (), {"headers": {"retry-after": "7"}})()


async def test_provider_failure_has_structured_metadata_and_updates_monitor(caplog):
    caplog.set_level(logging.DEBUG, logger="bot.ai.service")
    cause = RateLimitError()

    class FailingProvider(ReplyProvider):
        async def complete(self, system, user):
            raise AIUnavailable("The AI provider is rate limiting requests.") from cause

    observer = Observer()
    ai = AssessmentAI(FailingProvider([]), 5, 30, observer=observer)

    with pytest.raises(AIUnavailable) as captured:
        await ai._json_call("system", "user", lambda payload: payload, kind="chat")

    assert captured.value.request_id
    assert captured.value.error_category == "rate_limit"
    assert len(observer.failures) == 1
    assert observer.failures[0].request_id == captured.value.request_id
    assert observer.successes == 0

    (provider_failed,) = records_for(caplog, "ai.provider.failed")
    (unavailable,) = records_for(caplog, "ai.unavailable")
    (request_failed,) = records_for(caplog, "ai.request.failed")
    for record in (provider_failed, unavailable, request_failed):
        assert record.fields["request_id"] == captured.value.request_id
        assert record.fields["provider"] == "kilo"
        assert record.fields["operation"] == "chat"
    assert provider_failed.fields["error_category"] == "rate_limit"
    assert provider_failed.fields["http_status"] == 429
    assert provider_failed.fields["provider_error_code"] == "rate_limit_exceeded"
    assert provider_failed.fields["provider_request_id"] == "provider-req-456"
    assert provider_failed.fields["retry_after_seconds"] == 7
    assert "provider response must not be copied" not in caplog.text


async def test_unusable_provider_response_is_not_counted_as_outage(caplog):
    caplog.set_level(logging.DEBUG, logger="bot.ai.service")
    observer = Observer()
    provider = ReplyProvider([AIError("The model declined this request.")])
    ai = AssessmentAI(provider, 5, 30, observer=observer)

    with pytest.raises(AIError) as captured:
        await ai._json_call("system", "user", lambda payload: payload, kind="explain")

    assert captured.value.error_category == "provider_response_rejected"
    assert captured.value.request_id
    assert observer.successes == 1
    assert observer.failures == []
    assert not records_for(caplog, "ai.provider.failed")
    (failed,) = records_for(caplog, "ai.request.failed")
    assert failed.fields["error_category"] == "provider_response_rejected"



async def test_empty_replies_are_response_failures_not_provider_outages(caplog):
    caplog.set_level(logging.DEBUG, logger="bot.ai.service")
    observer = Observer()
    ai = AssessmentAI(ReplyProvider(["", ""]), 5, 30, observer=observer)

    with pytest.raises(AIError) as captured:
        await ai._json_call("system", "user", lambda payload: payload, kind="generate")

    assert captured.value.error_category == "invalid_response"
    assert observer.successes == 2
    assert observer.failures == []
    assert not records_for(caplog, "ai.provider.failed")
    assert len(records_for(caplog, "ai.response.invalid")) == 2
    assert len(records_for(caplog, "ai.request.succeeded")) == 2


async def test_provider_exception_credentials_and_free_form_cause_are_not_logged(caplog):
    caplog.set_level(logging.DEBUG, logger="bot.ai.service")
    api_key = "TEST_API_KEY_DO_NOT_LOG"
    bearer = "TEST_BEARER_TOKEN_DO_NOT_LOG"

    cause = RateLimitError()
    cause.args = (f"Authorization: Bearer {bearer}; api_key={api_key}",)
    cause.body = {
        "error": {
            "type": "rate_limit_error",
            "code": "rate_limit_exceeded",
            "message": f"provider echoed {api_key} and {bearer}",
        }
    }

    class FailingProvider(ReplyProvider):
        async def complete(self, system, user):
            raise AIUnavailable("The AI provider is rate limiting requests.") from cause

    ai = AssessmentAI(FailingProvider([]), 5, 30)
    with pytest.raises(AIUnavailable) as captured:
        await ai._json_call("private system prompt", "private user prompt",
                            lambda payload: payload, kind="chat")

    rendered_json = "\n".join(JsonFormatter().format(record) for record in caplog.records)
    rendered = caplog.text + rendered_json + str(captured.value)
    assert api_key not in rendered
    assert bearer not in rendered
    assert "private system prompt" not in rendered
    assert "private user prompt" not in rendered
    assert "provider_error_code=rate_limit_exceeded" in caplog.text
