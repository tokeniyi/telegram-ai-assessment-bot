# AI provider observability — Summary

| | |
|---|---|
| Feature | AI provider error logging and diagnostics |
| Branch | **feat/ai-provider-observability-audit** |
| Pull request | [#21](https://github.com/tokeniyi/telegram-ai-assessment-bot/pull/21) |
| Status | Documentation PR #21 open for review; remediation remains outstanding |

## Accomplished

- Reviewed provider exception handling in bot/ai/providers.py.
- Reviewed AI request execution, response validation, retry behaviour and observer notifications in bot/ai/service.py.
- Reviewed structured logging/privacy expectations in bot/logs.py.
- Reviewed outage monitoring and administrator notifications in bot/alerts.py.
- Reviewed chat classification and grading failure reporting in bot/handlers/chat.py and bot/handlers/work.py.
- Compared the findings with the current tests, CI setup and existing implementation-documentation conventions.
- Documented all seven failure categories, cross-cutting diagnostic gaps, the response-logging privacy issue, event schema, correlation-ID lifecycle, implementation touchpoints and provider-specific test matrix.
- Implemented the provider/service/handler logging changes and added offline regression tests in this same branch.

## Changes and decisions

1. **Keep the existing architecture.** Provider adapters should continue translating SDK exceptions; AssessmentAI should own request lifecycle/validation; AIMonitor should continue to track provider availability; handlers should record the operation outcome.
2. **Do not conflate availability with response quality.** AIUnavailable remains the outage signal. An invalid response or content refusal should be recorded as an AI operation failure without incrementing provider outage state.
3. **Use one correlation ID per logical request.** A response-validation retry is another attempt of the same operation and retains the same ID.
4. **Record safe provider metadata.** Include provider, model, operation, SDK exception class, status, scalar provider error code/type, provider request ID, retry delay and connection-cause type only when reliably available.
5. **Do not log raw prompts or outputs.** The current raw-response excerpt in the validation warning conflicts with the privacy policy documented by bot/logs.py and should be removed.
6. **Do not add a database migration.** The proposed diagnostic fields can remain in structured logs; no persistent request ledger is justified by the present requirements.
7. **Test with mocked SDKs.** No real provider request or production credential should be required to test exception mappings.

## Outstanding work

This PR now includes the runtime fixes and regression tests alongside the audit documentation. The implementation includes:

- add consistent provider diagnostics and request correlation in the AI service;
- replace raw-response logging with safe response metadata;
- make successful request events visible at INFO;
- add structured retry/final-failure events and propagate request IDs into relevant handler events;
- add mocked Anthropic/OpenAI-compatible exception tests and service privacy/correlation tests;
- run the full PostgreSQL-backed test suite and record exact results.

The issue-by-issue remediation and its implementation status are in [issues-and-fixes.md](issues-and-fixes.md), the design and code changes are in [implementation.md](implementation.md), and the test coverage/results are in [testing.md](testing.md).

## Final status

**Runtime implementation and regression tests are included in this feature branch.** No local pytest run was performed. The repository's existing PR CI workflow is the authoritative full-suite verification and must pass before this work is considered ready to merge. Do not treat it as deployed until PR #21 is merged.

## Pull request

[#21 — AI provider observability audit and remediation plan](https://github.com/tokeniyi/telegram-ai-assessment-bot/pull/21)


## Implemented runtime changes

- Correlated AI request IDs across provider attempts, malformed-response retries, chat failures and grading failures.
- Structured start/success/provider-failure/invalid-response/retry/final-failure events.
- Safe extraction of provider and SDK diagnostics, including status, error code/type, provider request ID, Retry-After and network cause details.
- Conservative distinction between rate limits and confirmed quota exhaustion.
- Removal of raw model response excerpts and model-supplied validation values from AI validation logging.
- Safe generic provider HTTP error messages.
- Compatibility with existing ai.request and ai.unavailable event consumers.

## Added regression tests

- tests/test_ai_providers.py
- tests/test_ai_observability.py
- Handler correlation assertions in tests/test_chat.py and tests/test_visibility.py.

**Verification:** CI status pending as of this update. No local test execution or live-provider request was performed.
