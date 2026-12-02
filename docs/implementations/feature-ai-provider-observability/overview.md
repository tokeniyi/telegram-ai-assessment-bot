# AI provider observability — Feature overview

| | |
|---|---|
| Feature | AI provider error logging and diagnostics |
| Branch | `feat/ai-provider-observability-audit` |
| Pull request | [#21](https://github.com/tokeniyi/telegram-ai-assessment-bot/pull/21) |
| Status | Runtime implementation and follow-up corrections included; full-suite CI passed on the verified code/test commit |

## Objective

Document the gaps between detecting an AI-provider failure and having enough safe, correlated diagnostic information to investigate it in production. Define a focused remediation plan that strengthens the existing provider, service, logging and alert layers without replacing the current architecture.

## Audit baseline

This is a source-level review of `main` at commit `721ace12d23012c28dc5adda024df984ab844b91` (reviewed 1 December 2026). The inspected areas are:

- [`bot/ai/providers.py`](../../../bot/ai/providers.py) — Anthropic and OpenAI-compatible SDK calls and exception translation.
- [`bot/ai/service.py`](../../../bot/ai/service.py) — request execution, JSON parsing, response validation, retries and the availability observer.
- [`bot/logs.py`](../../../bot/logs.py) — text/JSON structured event output and the documented logging privacy rule.
- [`bot/alerts.py`](../../../bot/alerts.py) — provider outage tracking and administrator notifications.
- [`bot/handlers/work.py`](../../../bot/handlers/work.py) — grading failure reporting.
- [`bot/handlers/chat.py`](../../../bot/handlers/chat.py) — chat classification failure handling.
- Existing tests, CI configuration and [implementation documentation](../README.md).

The repository is the source of truth for the current-state assessment. The pasted audit supplied the initial checklist; statements below were checked against the inspected source.

## Scope

**In scope**

- All seven provider/response failure categories: authentication, rate limit or exhausted quota, model not found, insufficient permissions, connection failure, provider HTTP/server error and unusable AI response.
- Missing provider, exception, status, provider error-code, request-ID and retry metadata.
- A correlation ID spanning the logical AI operation, including a malformed-response retry and its caller-side failure event.
- Consistent structured lifecycle events and production visibility for successful requests.
- Removal of raw model output from validation logs and tests that protect the privacy rule.
- Provider-specific mocked tests, with no live API calls or credentials.

**Out of scope**

- Replacing the Anthropic or OpenAI-compatible SDK adapters.
- Switching providers/models, changing provider quotas, or changing administrator outage thresholds and notification policy.
- Logging prompts, student answers, uploaded material, generated assessment content, API keys, authorization headers or complete provider response bodies.
- Database migrations. The proposed correlation and diagnostic fields belong in logs; they do not require persistent request records.

## Findings at a glance

The seven categories already have basic exception handling in both provider adapters. `AIUnavailable` is used for provider/transport failures; `AIError` is also used for responses that arrive but cannot be used. That separation is valuable and should remain.

The principal gaps are:

1. Provider identity and a logical request ID are not consistently recorded.
2. SDK exception metadata is reduced to a safe display message; status is included in some translated messages, but provider error codes/types, request IDs and retry information are not exposed as structured fields.
3. Network failures lose the useful distinction between DNS, refused connections, timeouts, TLS failures and interrupted connections.
4. Rate limiting and exhausted quota are not reliably distinguished when the provider exposes enough information to do so.
5. The successful event is `ai.request` at `DEBUG`, so an `INFO` production configuration can hide successful requests.
6. Invalid-response validation logs up to 300 characters of the raw model reply, contrary to the privacy contract in `bot/logs.py`.
7. There is no dedicated provider exception test module covering both SDK adapters and all seven categories.

See [issues and fixes](issues-and-fixes.md) for the category-by-category findings and [implementation plan](implementation.md) for the proposed design.

## Expected outcome

An operator should be able to identify the provider, configured model, operation, failure category, relevant HTTP/provider metadata, attempt and duration from Railway logs; follow one logical operation across retries and the caller; and do so without exposing prompts, student content, model output or credentials.

## Builds on

- The existing `AIProvider`, `AIUnavailable`, `AIError` and `AssessmentAI` abstractions.
- `bot/logs.py` and its current text/JSON event format.
- `AIMonitor` and the established rule that only provider availability failures count toward an outage.
- Existing offline test doubles and PostgreSQL-backed test harness.

Runtime changes and regression tests are included on this feature branch. The implementation record below distinguishes the source-level baseline from the fixes made.

## Implementation and verification status

- Provider error classification now uses explicit provider error codes/types before describing a 404 as a missing model. Explicit route/endpoint failures use `provider_endpoint_error`; ambiguous 404s remain `provider_http_error`.
- Regression tests cover model-versus-endpoint 404s, ambiguous/missing metadata, malformed Retry-After, empty provider responses and credential-string privacy.
- The earlier full-suite run (#64) passed 366 tests with 2 skipped, before the follow-up tests were added.
- Full-suite CI workflow #65 completed successfully on commit `63c835765cfb0f166e2b2544f5d3ebaa317c119c`: **382 passed, 2 skipped in 140.03 seconds**. This commit contains the runtime correction and expanded regression tests. Subsequent commits updated documentation only; no source or test files changed after the verified commit.
- No live provider API request or production credential was used. This branch is not deployed until PR #21 is merged.
