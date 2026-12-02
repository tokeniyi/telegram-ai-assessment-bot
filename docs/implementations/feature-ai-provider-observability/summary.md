# AI provider observability — Summary

| | |
|---|---|
| Feature | AI provider error logging and diagnostics |
| Branch | `feat/ai-provider-observability-audit` |
| Pull request | [#21](https://github.com/tokeniyi/telegram-ai-assessment-bot/pull/21) |
| Status | Runtime implementation and follow-up corrections included; full-suite CI passed; not yet merged |

## Objective

Improve production diagnosis of AI-provider failures without replacing the existing provider, service, monitoring or handler architecture. Protect student, assessment, prompt and provider data from being copied into diagnostic logs.

The audit baseline is `main` at `721ace12d23012c28dc5adda024df984ab844b91`. The issue-by-issue report records the source-level findings before implementation.

## Implemented changes

- Added a request ID for each logical `AssessmentAI` operation and retained it across malformed-response retries.
- Added structured request-start, success, provider-failure, invalid-response, retry and final-failure events.
- Promoted successful request visibility to INFO while retaining legacy `ai.request` and `ai.unavailable` events.
- Added safe provider diagnostics: SDK exception class/category, HTTP status, provider error type/code, provider request ID, Retry-After and network cause type/errno when present.
- Distinguished quota exhaustion only when a recognized provider code confirms it.
- Corrected 404 classification: explicit model codes/types map to `model_not_found`; explicit endpoint/route codes map to `provider_endpoint_error`; ambiguous 404s remain `provider_http_error`.
- Removed raw model output and free-form provider HTTP messages from the relevant diagnostic events.
- Propagated request IDs into chat classification and grading failure events.
- Preserved the distinction between `AIUnavailable` (provider unavailability) and `AIError` (response received but unusable).
- Kept the existing architecture and avoided database migrations or new environment settings.

## Regression tests

- `tests/test_ai_providers.py`: mocked provider exception translation, safe cause chaining, status/category mapping, 404 model-versus-endpoint classification, absent metadata, malformed Retry-After, quota codes and empty responses for both adapters.
- `tests/test_ai_observability.py`: event levels, request correlation, retries, malformed/empty responses, observer semantics, prompt/output privacy and credential-string privacy in text/JSON logs.
- `tests/test_chat.py` and `tests/test_visibility.py`: handler-level request correlation.
- `tests/test_flow.py` and `tests/test_chat.py`: outage simulations use `AIUnavailable` where they represent provider/transport failures.

All new provider tests are offline and mocked. They do not use real provider credentials or make live API requests.

## Verification

- Earlier full-suite workflow #64 passed **366 tests, 2 skipped**, before the follow-up regression tests.
- Full-suite CI workflow #65 completed successfully on commit `63c835765cfb0f166e2b2544f5d3ebaa317c119c`: **382 passed, 2 skipped in 140.03 seconds**. This commit contains the runtime correction and expanded regression tests. Subsequent commits updated documentation only; no source or test files changed after the verified commit.
- No local pytest run or live-provider verification is claimed.

## Operational boundaries

- Request correlation covers `AssessmentAI` operations. Direct OCR-provider calls and the separate `/status` health check remain outside this lifecycle.
- Provider metadata is best-effort. Unavailable fields are omitted rather than inferred.
- This PR is not deployed until merged into `main`.

## Related documentation

- [Feature overview](overview.md)
- [Implementation and design](implementation.md)
- [Issues and fixes](issues-and-fixes.md)
- [Testing and verification](testing.md)
