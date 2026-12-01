# AI provider observability — Issues and fixes

| | |
|---|---|
| Feature | AI provider error logging and diagnostics |
| Branch | **feat/ai-provider-observability-audit** |
| Pull request | [#21](https://github.com/tokeniyi/telegram-ai-assessment-bot/pull/21) |
| Status | In review; source-level findings reviewed and runtime fixes implemented on this branch |

## Assessment basis

The findings below were checked against the current source on **main** at audit baseline **721ace12d23012c28dc5adda024df984ab844b91**. This is not a runtime test report. The original audit's seven categories are retained; where the current source differs from the pasted assessment, that distinction is stated explicitly.

## 1. Invalid API key

**Files:** bot/ai/providers.py, bot/ai/service.py

**Current behaviour**

- Both AnthropicProvider and OpenAICompatibleProvider catch the SDK's AuthenticationError.
- The adapter translates the exception into AIUnavailable with a safe configuration-oriented message.
- The translation uses exception chaining (raise ... from exc), so the original SDK exception is retained as the Python exception cause.
- AssessmentAI._complete() emits ai.unavailable with operation kind, model, duration and translated error; the provider name and original SDK details are not emitted as structured fields.

**Gap**

The log does not identify the provider consistently and does not expose the original exception class, HTTP status, provider error type/code or provider request ID. The cause exists in the exception chain but is not made searchable in the structured event.

**Recommended fix**

Keep the safe AIUnavailable message and exception chaining. At the service boundary, extract safe fields from the chained SDK exception: provider, exception class, status, scalar provider error type/code and request ID. Do not log a complete exception body or authorization details. Give the logical operation a correlation ID and include it in ai.provider.failed and ai.request.failed.

## 2. Rate limit / exhausted quota

**Files:** bot/ai/providers.py, bot/ai/service.py

**Current behaviour**

- Both providers catch RateLimitError.
- The OpenAI-compatible adapter says the provider is rate limiting requests or the quota is used up.
- The Anthropic adapter describes a rate limit and suggests trying again in a minute.
- Both are translated to AIUnavailable, then logged under the general ai.unavailable event.

**Gap**

The implementation does not reliably distinguish a temporary request-rate limit from exhausted billing/quota. HTTP status, structured provider error code/type, Retry-After and provider request ID are not separate searchable event fields. A 429 by itself does not tell the operator which condition occurred.

**Recommended fix**

Read structured provider error code/type and the Retry-After header when available. Classify as quota_exhausted only when a provider-specific code reliably identifies quota or billing exhaustion. Otherwise classify as rate_limit (or rate_limit_unknown) and preserve the status/code as metadata. Do not hard-code a one-minute recovery assumption when a provider-supplied retry delay is available. Keep the safe user-facing message generic when the cause is ambiguous.

## 3. Invalid model ID

**Files:** bot/ai/providers.py

**Current behaviour**

- Both provider adapters catch NotFoundError and translate it to AIUnavailable.
- The message identifies the configured model and suggests checking AI_MODEL; the OpenAI-compatible message also mentions AI_BASE_URL.
- Both adapters catch PermissionDeniedError separately, so a model-not-found response is not intentionally conflated with a permission-denied response.

**Gap**

Provider, status, provider error code/type and request ID are not structured fields. This makes it harder to distinguish a mistyped model, an incorrect gateway/base URL and other provider-specific 404 conditions from the log alone.

**Recommended fix**

Record error_category=model_not_found, provider, configured model, HTTP status, safe provider error type/code and provider request ID when present. Preserve the separate permission-denied classification. Do not infer that every 404 means the model identifier is wrong if the provider metadata indicates a different cause.

## 4. Insufficient model permissions

**Files:** bot/ai/providers.py

**Current behaviour**

Both adapters catch PermissionDeniedError and translate it into a safe message that the key is not allowed to use the configured model.

**Gap**

The structured event does not preserve the provider name, HTTP status, provider error type/code or request ID. A 403 is distinguishable from a 404 in the provider exception mapping, but the useful metadata is not searchable as independent fields.

**Recommended fix**

Emit error_category=permission_denied with provider, model, SDK exception class, HTTP status and safe provider error metadata. Keep the message separate from the diagnostic fields so operators can filter by category without parsing prose.

## 5. Network failure

**Files:** bot/ai/providers.py, bot/ai/service.py

**Current behaviour**

Both adapters catch APIConnectionError and translate it into a generic "could not reach the provider" message. The OpenAI-compatible version also points to AI_BASE_URL; Anthropic's message points to the network connection.

**Gap**

The diagnostic event collapses DNS resolution, connection refusal, timeout, TLS/SSL failure and interrupted/reset connections into one category. The underlying cause is not extracted into searchable fields. The cause may exist in the chained exception but is not consistently visible in Railway logs.

**Recommended fix**

Keep error_category=network and record the original SDK exception class plus the underlying cause class and safe numeric error code when available (for example, a timeout class or connection errno). Avoid emitting arbitrary exception text, local paths, full URLs with credentials or request details. A network failure may have no HTTP status or provider request ID; omit those fields rather than inventing them.

## 6. Provider server / HTTP error

**Files:** bot/ai/providers.py, bot/ai/service.py

**Current behaviour**

Both adapters catch SDK APIStatusError after the more specific authentication, permission, not-found and rate-limit exceptions. The translated message includes the HTTP status and SDK message. The service logs the translated error text.

**Gap**

The status is embedded in the message rather than emitted as a numeric field. Provider error type/code, request ID, retry delay, provider identity and operation context are not consistently recorded as structured diagnostic metadata. The exception message is not a substitute for these fields.

**Recommended fix**

Emit error_category=provider_http_error for remaining status failures and record numeric http_status, safe provider error type/code, provider request ID, Retry-After when valid, provider, model, operation, attempt and duration. Keep known 401/403/404/429 categories separate. This allows 500, 502, 503 and 504 incidents to be grouped and investigated without parsing free-form text.

## 7. Invalid AI response

**Files:** bot/ai/service.py, bot/logs.py

**Current behaviour**

The service has a response-validation pipeline:

1. The provider returns text.
2. parse_json_object() tries to extract a JSON object.
3. The relevant operation validates the JSON structure.
4. A ValueError or TypeError causes one retry.
5. A second invalid response raises AIError.

The provider is reported as successful as soon as it returns a response. That is correct for availability monitoring: malformed content is not proof that the provider is unreachable.

**Gaps**

- The successful provider event is currently named ai.request and logged at DEBUG; it can be hidden at production INFO log level.
- Invalid responses are logged with a generic warning rather than a dedicated structured ai.response.invalid event.
- The warning includes up to 300 characters of raw model output.
- No structured retry event identifies attempt 1 versus attempt 2.
- The final AIError is not consistently correlated with the initiating AI operation in caller logs.

The raw output is a privacy defect. Depending on the operation, it can contain generated assessment questions, reference answers, explanations derived from uploaded material or content related to student submissions. It conflicts with the explicit rule in bot/logs.py that event logs must not contain answer texts or document contents.

**Recommended fix**

- Replace the raw reply excerpt with response length and a bounded, sanitized validation error.
- Emit ai.response.invalid for each unusable response, ai.request.retry before the second attempt and ai.request.failed after the final permitted attempt.
- Promote the minimal successful outcome to INFO; keep high-volume start events at DEBUG.
- Include provider, model, operation, attempt and the same logical request ID throughout.
- Keep malformed-response failures separate from provider outages. Do not notify AIMonitor.ai_unavailable() for a response that arrived but could not be parsed.

## 8. Cross-cutting architectural findings

### Error classification and monitoring

The three existing layers are a sound design:

- **Provider layer — bot/ai/providers.py:** communicates with the SDK and translates provider-specific exceptions into AIUnavailable or AIError.
- **Service layer — bot/ai/service.py:** executes AI operations, times calls, validates responses and informs the observer.
- **Monitoring/application layer — bot/alerts.py and handlers:** tracks consecutive provider failures, notifies administrators and records operation-specific failures.

Keep the distinction between AIUnavailable and AIError. AIMonitor should continue to count actual provider unavailability, not malformed responses or content refusals.

### Provider identity

Both concrete adapters expose a provider name (AnthropicProvider has a class-level name; OpenAICompatibleProvider receives one in its constructor), but the service events do not include it consistently. Make it a standard event field.

### Request correlation

There is no consistent AI request ID in the current service lifecycle. Add one ID per logical AI operation and reuse it for validation retries. Attach it to the propagated exception so handler events can refer to the same operation.

### Traceback and exception details

The adapters already use exception chaining with raise ... from exc; it is inaccurate to say the original SDK exception is discarded. The issue is that the service does not extract its safe diagnostic attributes into structured logs. Prefer a safe metadata extractor over logging the whole exception string or an unsanitized traceback, which could expose response/request details or credentials.

### Existing handler visibility

- bot/handlers/chat.py currently logs chat classification failure as a free-form error message, without a structured event or request ID.
- bot/handlers/work.py emits grading.failed with operation identifiers, duration and an error string, but does not carry an AI request correlation ID.
- These are good points to add the request ID once the service attaches it to propagated AI errors.

## 9. Additional issues from the audit

| Issue | Verified current state | Recommended fix | Priority |
|---|---|---|---|
| Provider identification | Model is logged; provider is not a consistent field | Standardize provider on AI events | High |
| Request correlation | No logical request ID across service attempts and handler events | Add and propagate one correlation ID | High |
| Exception diagnostics | Original SDK exception is chained, but safe metadata is not extracted into event fields | Log SDK class, cause type, status, provider code/type and request ID where available | High |
| Retry visibility | JSON validation retries have no dedicated structured retry event | Emit ai.request.retry with attempt and request ID | Medium |
| Successful requests | ai.request is at DEBUG | Emit minimal ai.request.succeeded at INFO | Medium |
| Response privacy | Up to 300 characters of model output are logged | Remove payload excerpt; assert no response content appears in logs | High |
| Error classification | Provider codes and quota/rate-limit distinctions are not consistently preserved | Use provider metadata; retain an unknown category when evidence is insufficient | High |

## 10. Desired operational result

For a failed chat request, an operator should be able to filter Railway logs by the logical request ID and see the provider attempt and caller outcome. For example:

~~~text
event=ai.request.started request_id=req_8f21a provider=kilo model=kilo-auto/free operation=chat attempt=1
event=ai.provider.failed request_id=req_8f21a provider=kilo model=kilo-auto/free operation=chat error_category=rate_limit exception_type=RateLimitError http_status=429 duration_seconds=2.31
event=ai.request.failed request_id=req_8f21a provider=kilo model=kilo-auto/free operation=chat error_category=rate_limit
event=chat.classification.failed request_id=req_8f21a
~~~

The example describes the desired event sequence, not current log output. The operator should be able to establish which provider/model/operation failed, whether the application received an HTTP response, the provider's classification where available and which handler operation was affected—without viewing student or assessment content.

## 11. Overall assessment

| Area | Current assessment |
|---|---|
| Provider exception handling | Good foundation; seven basic categories already mapped |
| Error classification | Good foundation; provider metadata and quota distinction need refinement |
| Structured logging | Partial; generic events exist but lack common diagnostic fields |
| Railway debugging | Needs improvement; successes can be hidden and failures are weakly correlated |
| Administrator outage notifications | Existing database-backed monitoring is a good foundation |
| Invalid response diagnostics | Needs improvement; no dedicated structured lifecycle and raw output is logged |
| Logged-content privacy | Requires correction in code |
| Provider-specific tests | No dedicated SDK exception test module was found |

**Recommendation:** treat this as an observability and privacy improvement, not a provider architecture rewrite. The implementation plan is in [implementation.md](implementation.md); the proposed test and acceptance matrix is in [testing.md](testing.md).


## 12. Implementation status on the feature branch

The recommendations above have been applied in code. Follow-up regression tests cover 404 model-versus-endpoint classification, missing metadata, malformed Retry-After, empty provider replies and credential-string privacy. Full-suite CI workflow #65 completed successfully on commit `63c835765cfb0f166e2b2544f5d3ebaa317c119c`: **382 passed, 2 skipped in 140.03 seconds**. This commit contains the runtime correction and expanded regression tests. Subsequent commits updated documentation only; no source or test files changed after the verified commit.

| Original category / finding | Implemented change |
|---|---|
| Invalid API key | Authentication exceptions are classified as authentication. SDK exception type, status, safe provider code/type and provider request ID are extracted when present. |
| Rate limit / exhausted quota | RateLimitError is classified as rate_limit by default. quota_exhausted is used only for explicit known codes such as insufficient_quota, quota_exceeded and billing_hard_limit_reached. Retry-After is parsed when present. |
| Invalid model ID / endpoint | Explicit model error codes/types map to model_not_found; explicit endpoint/route codes map to provider_endpoint_error; ambiguous 404s remain provider_http_error. Permission failures remain distinct. |
| Insufficient model permissions | PermissionDeniedError is classified as permission_denied with safe status/code/request metadata. |
| Network failure | APIConnectionError is classified as network. Nested cause class and numeric errno are included when available; raw cause text is not logged. |
| Provider HTTP/server error | Remaining HTTP status exceptions use provider_http_error and structured HTTP status/provider metadata. Explicit endpoint/route 404 codes use provider_endpoint_error. Adapter error messages do not copy free-form provider messages. |
| Invalid AI response | Dedicated invalid/retry/final-failure events; response character count only; raw output and validation values are omitted from logs and the final error message. The provider success is still recorded, and the outage monitor is not incremented. |
| Provider identity and request correlation | Provider/model/operation/attempt/request_id are standard event fields. A single ID follows the logical request across validation attempts and into chat/grading failure events. |
| Successful request visibility | ai.request.succeeded is emitted at INFO; the prior ai.request DEBUG event is retained for compatibility. |
| Test coverage | New offline adapter and service observability suites plus handler-level correlation assertions. |

### Remaining limitations

- Provider metadata fields depend on what the SDK/provider actually returns. Missing metadata is omitted.
- Quota exhaustion is only detected for the explicitly enumerated provider error codes; other provider-specific codes may need to be added after observing real sanitized metadata.
- The new correlation lifecycle applies to AssessmentAI operations. Direct OCR provider invocations and the separate /status check are not wrapped by this request-ID lifecycle.
- The follow-up source and test changes passed full-suite CI run #65; later commits in this PR updated documentation only.
