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
- Documented all seven failure categories, cross-cutting diagnostic gaps, the response-logging privacy issue, recommended event schema, correlation-ID lifecycle, implementation touchpoints and a provider-specific test matrix.

## Changes and decisions

1. **Keep the existing architecture.** Provider adapters should continue translating SDK exceptions; AssessmentAI should own request lifecycle/validation; AIMonitor should continue to track provider availability; handlers should record the operation outcome.
2. **Do not conflate availability with response quality.** AIUnavailable remains the outage signal. An invalid response or content refusal should be recorded as an AI operation failure without incrementing provider outage state.
3. **Use one correlation ID per logical request.** A response-validation retry is another attempt of the same operation and retains the same ID.
4. **Record safe provider metadata.** Include provider, model, operation, SDK exception class, status, scalar provider error code/type, provider request ID, retry delay and connection-cause type only when reliably available.
5. **Do not log raw prompts or outputs.** The current raw-response excerpt in the validation warning conflicts with the privacy policy documented by bot/logs.py and should be removed.
6. **Do not add a database migration.** The proposed diagnostic fields can remain in structured logs; no persistent request ledger is justified by the present requirements.
7. **Test with mocked SDKs.** No real provider request or production credential should be required to test exception mappings.

## Outstanding work

This PR records the audit and implementation plan; it does not implement runtime fixes. The follow-up code change should:

- add consistent provider diagnostics and request correlation in the AI service;
- replace raw-response logging with safe response metadata;
- make successful request events visible at INFO;
- add structured retry/final-failure events and propagate request IDs into relevant handler events;
- add mocked Anthropic/OpenAI-compatible exception tests and service privacy/correlation tests;
- run the full PostgreSQL-backed test suite and record exact results.

The issue-by-issue remediation is in [issues-and-fixes.md](issues-and-fixes.md), the proposed architecture is in [implementation.md](implementation.md), and validation requirements are in [testing.md](testing.md).

## Final status

**Audit and documentation prepared. Runtime implementation and the new provider-specific verification remain outstanding.** No tests were run locally; the repository's existing PR CI workflow runs the current full test suite, but that baseline suite does not yet contain the proposed observability-specific tests. Do not treat the proposed fixes as deployed or complete.

## Pull request

[#21 — AI provider observability audit and remediation plan](https://github.com/tokeniyi/telegram-ai-assessment-bot/pull/21)
