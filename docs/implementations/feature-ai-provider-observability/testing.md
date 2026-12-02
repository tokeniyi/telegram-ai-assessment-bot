# AI provider observability — Testing plan

| | |
|---|---|
| Feature | AI provider error logging and diagnostics |
| Branch | **feat/ai-provider-observability-audit** |
| Pull request | [#21](https://github.com/tokeniyi/telegram-ai-assessment-bot/pull/21) |
| Status | Follow-up regression tests included; full-suite CI passed on the code/test commit |

## 1. Current test coverage

The repository has useful existing AI-related tests:

| Existing test file | Relevant coverage |
|---|---|
| tests/test_units.py | JSON extraction/parsing and question/grade normalization |
| tests/test_deploy.py | Application lifecycle and failure/recovery behaviour using the fake provider |
| tests/test_chat.py | Conversational AI behaviour through the fake provider |
| tests/test_recovery.py | Failed and interrupted work recovery |
| tests/conftest.py | Fake AI provider, Telegram API harness and PostgreSQL test isolation |

The audit baseline did not contain dedicated provider/observability test modules. This branch adds tests/test_ai_providers.py and tests/test_ai_observability.py. The first uses mocked SDK exception classes and clients; the second captures service events and verifies correlation, retries, privacy and observer behaviour.

## 2. Added test modules

### tests/test_ai_providers.py

Use mocked SDK clients and exception objects for both provider adapters. Do not make real provider requests and do not require API credentials.

| Test area | Required assertions |
|---|---|
| Authentication | Both adapters translate authentication failures into AIUnavailable and preserve the original exception as __cause__. |
| Rate limit | Both adapters classify rate limits without falsely assuming quota exhaustion. |
| Quota exhaustion | A reliable provider-specific quota/billing code is classified as quota_exhausted; missing or ambiguous metadata remains rate_limit/rate_limit_unknown. |
| Invalid model / endpoint | Explicit model error code/type maps to model_not_found; explicit endpoint/route code maps to provider_endpoint_error; ambiguous 404 remains provider_http_error. PermissionDeniedError remains distinct. |
| Permission | PermissionDeniedError maps to permission_denied. |
| Connection | APIConnectionError maps to network and retains safe cause-class/errno diagnostics where available. |
| HTTP/status | Other APIStatusError cases retain numeric HTTP status and safe provider code/type/request ID; 404 classification requires explicit model or endpoint evidence. |
| Retry-After | A valid provider header is parsed; missing or malformed values are omitted rather than guessed. |
| Missing metadata | No request ID, response headers or provider error body does not crash diagnostics extraction. |

Use parameterized tests where the two adapters share the same expected behaviour, but retain provider-specific test cases for SDK differences.

### tests/test_ai_observability.py

Test the service independently with a fake provider and captured logs.

| Test area | Required assertions |
|---|---|
| Request identity | Every logical operation gets a request ID; it appears on every attempt event and on the propagated AI exception. |
| Successful request | A successful response emits ai.request.succeeded at INFO with provider, model, operation and duration. |
| Provider failure | ai.provider.failed and ai.request.failed contain the same request ID and the safe diagnostic metadata. |
| Invalid first response | ai.response.invalid and ai.request.retry are emitted with attempt=1; attempt 2 retains the same request ID. |
| Invalid final response | The second invalid response emits ai.request.failed with error_category=invalid_response. |
| No outage false positive | A malformed response triggers neither AIMonitor.ai_unavailable() nor an outage increment; provider success is still observed. |
| Response privacy | A unique sentinel embedded in the raw AI response does not appear in captured logs. |
| Prompt privacy | Unique sentinels in the system prompt, user prompt, student submission and uploaded material do not appear in captured logs. |
| Credential privacy | Fake API keys, bearer tokens and authorization values do not appear in captured logs or formatted exception diagnostics. |
| Empty response | Empty provider output is reported as a response/provider-quality failure, not a network outage. |
| Handler correlation | chat.classification.failed and grading.failed carry the same request ID as the corresponding service failure. |
| Log formats | Text and JSON formatters retain the event name and fields; omitted optional metadata remains absent. |

## 3. Seven-category acceptance matrix

The implementation should not be considered complete until both provider adapters and the service-level diagnostics satisfy the relevant checks.

| Category | Event classification | Required diagnostic evidence |
|---|---|---|
| Invalid API key | authentication | Provider, SDK exception class, status/code/request ID when available |
| Rate limit / exhausted quota | rate_limit or quota_exhausted | Status, provider code/type, retry delay and request ID when available; quota only with reliable evidence |
| Invalid model ID / endpoint | model_not_found only with an explicit model code/type; provider_endpoint_error with an explicit endpoint/route code; otherwise provider_http_error | Configured model/provider and available status, code/type and request ID |
| Insufficient permissions | permission_denied | Provider, model, status and provider code/request ID |
| Network failure | network | SDK exception class and underlying cause class/errno when available |
| Provider server error | provider_http_error | Numeric status, provider error code/type, request ID and retry metadata |
| Invalid AI response | invalid_response | Validation error, response length, attempt and logical request ID; never raw response text |

## 4. Privacy regression checks

The most important regression test is that response content is not logged.

Use distinct sentinel values in a fake response and in fake request input. Capture every log record, render the configured formatter, and assert that none of the sentinel values or fake secrets occur in the output. Assert that metadata such as response length, attempt count, validation error category and request ID remains available.

Do not test only the JSON formatter. The default text formatter must also avoid leaking response content. The event helper currently accepts arbitrary field values, so safety must be enforced by the event call sites/diagnostic extractor and verified across both formats.

## 5. Test methodology and commands

The existing test suite requires PostgreSQL. CI starts PostgreSQL 16 and sets:

~~~bash
TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/bot_test
~~~

Recommended commands after implementation:

~~~bash
# Focused provider mapping tests
python -m pytest -q tests/test_ai_providers.py

# Focused event/correlation/privacy tests
python -m pytest -q tests/test_ai_observability.py

# Existing regression suite
python -m pytest -q

# Optional syntax/import check
python -m compileall -q bot tests
~~~

The CI workflow at .github/workflows/tests.yml already runs the full pytest suite on pull requests and pushes to main. The implementation should extend the test suite, not introduce a separate CI job unless there is a demonstrated need.

## 6. Verification status

The original full-suite workflow **#64** completed successfully with **366 passed, 2 skipped**, before the follow-up edge-case tests were added.

Full-suite CI workflow #65 completed successfully on commit `63c835765cfb0f166e2b2544f5d3ebaa317c119c`: **382 passed, 2 skipped in 140.03 seconds**. This commit contains the runtime correction and expanded regression tests. Subsequent commits updated documentation only; no source or test files changed after the verified commit.

The workflow ran `python -m pytest -q` with PostgreSQL 16. No live provider API request or production credential is used by the provider regression tests. No local pytest run is claimed.


## 7. Tests added in this implementation

- tests/test_ai_providers.py: mocked exception translation for both adapters, cause chaining, HTTP status errors, 404 model-versus-endpoint classification, ambiguous/missing metadata, malformed Retry-After, quota code classification, empty provider responses and safe cause metadata.
- tests/test_ai_observability.py: INFO-level success visibility; one request ID across retry attempts; validation and empty-response failure semantics; response/prompt privacy; credential-string privacy in text and JSON logs; final failure metadata; and provider-response rejection remaining distinct from outages.
- tests/test_chat.py: verifies chat handler failure event uses the same request ID as the service failure.
- tests/test_visibility.py: verifies grading failure event shares the service request ID and network category.
- tests/test_flow.py and tests/test_chat.py: outage simulations use AIUnavailable where they mean a provider/transport outage.

The tests are offline/mock based and are intended to run as part of the existing full pytest workflow. Exact pass/fail counts must be recorded after CI completes.
