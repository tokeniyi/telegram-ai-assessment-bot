# AI provider observability — Implementation plan

| | |
|---|---|
| Feature | AI provider error logging and diagnostics |
| Branch | `feat/ai-provider-observability-audit` |
| Pull request | [#21](https://github.com/tokeniyi/telegram-ai-assessment-bot/pull/21) |
| Status | In review; runtime fixes and regression tests implemented |

## 1. Design principles

1. **Keep the current layers.** Provider adapters translate SDK-specific failures; `AssessmentAI` owns logical request lifecycle, validation and correlation; `AIMonitor` continues to track provider availability; handlers report operation-level failures.
2. **Separate availability from usability.** A provider response that arrives but contains malformed JSON is evidence that the provider answered. It should emit a response-quality failure, not increment the outage counter. Only `AIUnavailable` should call `AIMonitor.ai_unavailable()`.
3. **Prefer structured, safe metadata.** Log error categories and provider metadata instead of free-form request/response bodies.
4. **One ID per logical operation.** A validation retry is a second attempt of the same logical operation and must retain its correlation ID.
5. **No schema migration.** Correlation IDs and diagnostic metadata are transient log fields. Do not persist them unless a separately justified retention/query requirement emerges.

## 2. Proposed event lifecycle

Use the following stable event names. Include `request_id`, `provider`, `model` and `operation` on every event where those values are known.

| Event | Meaning | Suggested level |
|---|---|---|
| `ai.request.started` | One provider attempt begins | DEBUG |
| `ai.request.succeeded` | Provider returned a response for an attempt | INFO |
| `ai.provider.failed` | SDK/provider/transport request failed | ERROR |
| `ai.response.invalid` | A returned response failed parsing or validation | WARNING |
| `ai.request.retry` | The service is retrying an invalid response | WARNING |
| `ai.request.failed` | The logical operation exhausted its allowed attempts or failed before validation | ERROR |

The success event should replace the current `ai.request` DEBUG-only event. Keep the high-volume start event at DEBUG; promote the minimal success outcome to INFO so production operators can see successful requests when `LOG_LEVEL=INFO`.

A typical successful request:

```json
{
  "event": "ai.request.succeeded",
  "request_id": "req_8f21a...",
  "provider": "kilo",
  "model": "kilo-auto/free",
  "operation": "chat",
  "attempt": 1,
  "duration_seconds": 0.31
}
```

A provider failure:

```json
{
  "event": "ai.provider.failed",
  "request_id": "req_8f21a...",
  "provider": "kilo",
  "model": "kilo-auto/free",
  "operation": "chat",
  "attempt": 1,
  "error_category": "rate_limit",
  "exception_type": "RateLimitError",
  "http_status": 429,
  "provider_error_code": "rate_limit_exceeded",
  "provider_request_id": "provider-request-id",
  "duration_seconds": 2.31
}
```

An invalid response:

```text
event=ai.response.invalid
request_id=req_8f21a...
provider=kilo
model=kilo-auto/free
operation=generate
attempt=1
validation_error="reply is not a JSON object"
response_length=1240
```

The examples are target formats, not events already emitted by the current code. Omit unavailable fields rather than writing misleading placeholders.

## 3. Correlation ID lifecycle

- Generate a cryptographically random identifier at the start of each top-level `_json_call` (for example, `req_` plus a UUID).
- Pass the same ID and the current attempt number into `_complete`.
- Use that ID for start, success, provider-failure, response-invalid, retry and final request-failed events.
- Attach the ID to the raised `AIError`/ `AIUnavailable` in a documented attribute (for example, `request_id`) before re-raising.
- Add the ID to the relevant caller event, such as `chat.classification.failed` or `grading.failed`, so an operator can search from service execution through the user-facing operation.
- A new, separate user operation must receive a new ID. Do not reuse a Telegram user ID, submission ID or assessment ID as a correlation ID.

A malformed response followed by a retry remains one logical request with attempts 1 and 2. A separate later request gets a new ID.

## 4. Provider metadata extraction

Add a small, defensive helper at the service boundary (or a narrowly scoped diagnostic module) that reads only known, safe SDK attributes from the original exception preserved as `AIUnavailable.__cause__`.

| Field | Source to inspect | Rule |
|---|---|---|
| `provider` | `provider.name` | Always include when available; set `AnthropicProvider.name = "anthropic"` explicitly for consistency. |
| `model` | `provider.model` | Configured model; do not include prompt text. |
| `exception_type` | Original SDK exception class | Record the class name, not its full string representation. |
| `http_status` | SDK status exception's `status_code` | Omit for failures with no HTTP response. |
| `provider_error_type` / `provider_error_code` | Known fields under SDK error body | Extract only scalar `type`/`code` values; never serialize the entire body. |
| `provider_request_id` | SDK `request_id` and documented response headers | Omit when absent. |
| `retry_after_seconds` | Parsed `Retry-After` response header when valid | Preserve the provider's value; do not invent a delay. |
| `cause_type` | Underlying connection exception in the cause chain | Useful for DNS, timeout, TLS, refused and reset distinctions. |
| `cause_errno` | Safe numeric OS error code, when present | Omit arbitrary exception text and local paths. |
| `duration_seconds` | `time.monotonic()` around the provider attempt | Use a consistent field name and precision. |

The helper must tolerate different SDK versions and incomplete/malformed error objects. Metadata extraction must never replace the original exception or cause the request itself to fail.

### Error categories

| Category | Classification rule |
|---|---|
| `authentication` | SDK authentication exception |
| `permission_denied` | SDK permission-denied exception |
| `model_not_found` | Explicit provider error code/type identifies a missing model; a 404 alone is insufficient |
| `rate_limit` | Rate-limit exception with no reliable quota-exhaustion signal |
| `quota_exhausted` | Only when a structured provider code/type reliably indicates quota or billing exhaustion |
| `network` | Connection exception; add a cause subtype when safely available |
| `provider_endpoint_error` | Explicit provider error code/type identifies a missing or invalid endpoint/route |\n| `provider_http_error` | Other HTTP status/API status failures, including ambiguous 404s |
| `provider_response_rejected` | Provider returned a response but the SDK/provider rejected its content or finish reason |
| `invalid_response` | Response arrived but JSON parsing or application validation failed |

A 429 alone does not prove that quota is exhausted. If the provider does not supply a reliable discriminator, retain `rate_limit` (or a documented `rate_limit_unknown`) and keep the original status/code metadata. This is safer than telling an operator to wait for a quota/billing problem.

### Exception safety

The adapters already translate SDK exceptions with `raise AIUnavailable(...) from exc`. Preserve that chaining. At the logging boundary, record the original exception class and safe structured attributes. Do not blindly log `str(original_exception)`, complete SDK response bodies or an unsanitized traceback: these may contain response/request details or credentials. If stack traces are later required, add a redaction layer and prove it with secret-leak tests first.

## 5. Invalid-response handling

The current JSON pipeline is useful: it parses and validates a response, retries once on `ValueError`/`TypeError`, and raises `AIError` after the second invalid response. Keep that behaviour unless provider-specific tests reveal a separate defect.

Replace the current warning that appends `reply[:300]` with a structured `ai.response.invalid` event containing:

- logical `request_id`, provider, model, operation and attempt;
- a safe validation error (bounded length and no embedded payload excerpts);
- response length in characters, if known;
- optionally a small set of non-content response metadata such as finish reason, if the adapter makes it available safely.

Emit `ai.request.retry` before the second attempt. After the final invalid response, emit `ai.request.failed` with `error_category=invalid_response`. Do not call `AIMonitor.ai_unavailable()`: the provider did answer. Preserve the existing retry count of one unless a separate reliability change is approved.

Provider-level `AIError` cases such as refusal, truncation or an empty provider response should also get an operation failure event, but must remain distinct from transport unavailability.

## 6. Caller and monitoring integration

- In `AssessmentAI`, continue notifying `AIMonitor.ai_unavailable()` only for `AIUnavailable`; continue calling `ai_succeeded()` when the provider returned a response, even if later validation fails.
- Attach the logical `request_id` to propagated AI exceptions.
- Replace free-form chat failure logging with a structured `chat.classification.failed` event carrying the same ID.
- Include the ID in `grading.failed` and other AI operation failure events where the exception is available.
- Keep student-facing and administrator-facing messages actionable and concise. Correlation IDs and provider internals belong in logs; do not expose them to students.
- Do not change the current outage threshold, database-backed alert de-duplication or recovery messaging as part of this observability change.

## 7. Test plan for the implementation

Create `tests/test_ai_providers.py` with mocked Anthropic and OpenAI-compatible SDK clients. Cover exception mapping and safe metadata extraction without network access. Add service-level tests for event lifecycle, retries, correlation and redaction. See [testing.md](testing.md) for the full acceptance matrix.

## 8. Expected code touchpoints

| File | Planned responsibility |
|---|---|
| `bot/ai/providers.py` | Normalize provider identity; preserve SDK causes; expose safe response metadata only where required by the service |
| `bot/ai/service.py` | Logical request ID, attempt-aware lifecycle events, metadata extraction, response-redaction, and request ID on propagated AI errors |
| `bot/handlers/chat.py` | Structured chat failure event with request ID |
| `bot/handlers/work.py` | Carry request ID into grading failure events |
| `tests/test_ai_providers.py` | Mocked provider exception mapping tests |
| `tests/test_ai_observability.py` | Service event, retry, correlation and privacy tests |
| `bot/logs.py` | Only if the implementation needs a small formatter/field-safety adjustment; preserve existing text and JSON formats |

## Configuration and compatibility

No new environment variable is required for the core change. No database schema change is expected. Existing provider configuration, prompts, retry count, outage threshold, administrator messages and student-facing messages should remain compatible.

The implementation must keep both existing log formats working and must not introduce provider-specific network dependencies beyond the existing SDKs.


## 9. Implemented changes on this branch

The proposed design above has been applied in the feature branch.

| File | Implemented change |
|---|---|
| bot/ai/providers.py | AIError now carries request_id and error_category. Provider HTTP error messages no longer interpolate the provider's free-form response message, preventing that content from flowing into logs or administrator error records. |
| bot/ai/service.py | Each logical JSON operation gets one request ID reused across both validation attempts. Emits ai.request.started, ai.request.succeeded, ai.provider.failed, ai.response.invalid, ai.request.retry and ai.request.failed. Success is visible at INFO. Existing ai.request and ai.unavailable events remain for compatibility. |
| bot/ai/service.py | Safely extracts SDK exception class, category, HTTP status, scalar provider error type/code, request ID, Retry-After and connection cause class/errno. Quota exhaustion is only classified for a small explicit set of provider codes; otherwise 429 remains rate_limit. 404 responses require explicit model or endpoint/route signals; otherwise they remain provider_http_error. |
| bot/ai/service.py | Removes raw model output and model-supplied validation values from validation logs and final AIError messages. Invalid responses log only attempt, generic validation category, exception class and response character count. |
| bot/handlers/chat.py | Emits chat.classification.failed with the service request ID and failure category. |
| bot/handlers/work.py | Adds request ID, failure category and exception class to grading.failed. |
| tests/test_ai_providers.py | Adds offline mocked Anthropic and OpenAI-compatible exception-mapping and metadata tests. |
| tests/test_ai_observability.py | Covers success visibility, logical request correlation, malformed-response retry/failure, private-content redaction, rate-limit metadata, quota classification and outage-observer semantics. |
| tests/test_chat.py, tests/test_visibility.py, tests/test_flow.py | Cover handler correlation and use AIUnavailable for simulated transport outages while retaining AIError for unusable replies. |

### Compatibility and limits

- No database schema or environment-variable changes were made.
- The existing AIUnavailable versus AIError distinction remains: only provider unavailability increments outage monitoring; an unusable provider response counts as evidence the provider answered.
- The old ai.request DEBUG event and ai.unavailable warning event remain available to existing Railway filters.
- Provider error metadata is best-effort and omits missing or unsupported fields. Quota detection is deliberately conservative; unrecognized quota wording is not guessed.
- No unsanitized exception traceback or provider response body is written by the new AI request lifecycle.
- This service-level correlation covers the AssessmentAI request path. Direct OCR provider calls and the separate /status health check are not assigned these logical request IDs by this change.
- Full-suite CI workflow #65 completed successfully on commit `63c835765cfb0f166e2b2544f5d3ebaa317c119c`: **382 passed, 2 skipped in 140.03 seconds**. This commit contains the runtime correction and expanded regression tests. Subsequent commits updated documentation only; no source or test files changed after the verified commit. See testing.md for the test matrix and verification record.
