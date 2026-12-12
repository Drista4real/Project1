# Model 4 receipt extraction

Model 4 extracts receipts, including a receipt-level category.
The authenticated [receipt route](../../../../../docs/adr/0008-shared-ingestion-model-runtime.md)
uses Qwen and returns one expense draft for review. The standalone Streamlit
demo (`frontend/demo_pipeline.py`) also implements the Gemini image fallback
from [ADR 0004](../../../../../docs/adr/0004-three-tier-ai-and-modality-fallback.md).
It rereads the original image when Qwen extraction fails.
Configure compatible `GEMINI_AUDIO_MODEL` and `GEMINI_RECEIPT_MODEL` endpoints
for demo fallback. Fallback runs automatically in the background, without a Gemini
button or per-request approval dialog. User review before saving is separate
from fallback execution; manual correction is recovery if automation fails.
The target Tier 2 fallback orchestrator chooses text/audio/image by the failing
operation. Qwen extraction fallback triggers on errors/timeouts, truncated output,
schema/required-field failures or arithmetic inconsistency after accounting for
documented tax, fees and discounts. A self-reported confidence field is not a
calibrated probability. Category-only ambiguity uses Model 1, not image rereading.
After task-specific evaluation, a single Gemini media request may return both
extracted data and an allowed category. A complete validated result goes straight
to review; do not reclassify it in another cloud call. If the category is unresolved,
try the local classifier and retain a needs-review draft once the shared cloud
budget is exhausted. Demo orchestration is implemented; app orchestration and
combined semantic media extraction/category output await evaluation/integration.

Schemas use Pydantic v2 with forbidden extra fields, strict integer VND amounts,
positive item quantities, six Vietnamese categories, finite confidence in [0,1],
and valid ISO dates or null. Qwen2.5-VL extracts receipt documents only using
async `httpx` and the OpenAI-compatible chat completions API. Requests include
Base64 images and a JSON schema prompt. FPT Cloud requests send
`response_format=json_schema` with `strict=true`; other routes use JSON mode.
Every response is strictly validated by Pydantic before use; JSON mode alone
does not guarantee schema compliance. The demo's Gemini fallback uses the
asynchronous Google Gen AI SDK with `response_json_schema`.
The receipt parser strips a complete JSON Markdown fence and converts Vietnamese
day/month/year dates (with `/`, `-`, or `.` separators and a four-digit year) to
ISO dates before validation. Invalid dates, two-digit years, incorrect money
types, extra fields, and unsupported categories remain rejected.
Gemini also categorizes text in the authenticated `/api/v1/ingestion/text`
endpoint when the local classifier is unavailable or below its confidence
threshold. Money normalization remains deterministic and local. The Streamlit
demo now performs actual text category fallback through its separate pipeline.

Configure `OPENROUTER_API_KEY`, `QWEN_BASE_URL` (default
`https://openrouter.ai/api/v1`) and `QWEN_MODEL` (default
`qwen/qwen-2.5-vl-7b-instruct`). The optional `:free` route requires an available
provider. Route availability must be checked independently of key validity.
DashScope uses its compatible-mode base URL, `DASHSCOPE_API_KEY`, and native
`qwen2.5-vl-7b-instruct` model ID. No automatic provider/model substitution occurs.
Gemini calls use `GEMINI_API_KEY`. Chat reads `GEMINI_MODEL` and the optional
`GEMINI_FALLBACK_MODEL`. The demo uses `GEMINI_INPUT_MODEL` for text and
separate `GEMINI_AUDIO_MODEL`/`GEMINI_RECEIPT_MODEL` overrides for media
(otherwise `GEMINI_INPUT_MODEL`). Model access must be checked for the account.

The demo's Gemini client allows one logical request/one transport attempt with
a 20-second timeout; Qwen uses 15 seconds. It sends original media inline, then
validates output independently. Transcript recovery and unresolved image categories
use local classification once that budget is spent. Its extended receipt schema
supports separately printed tax/fee/discount adjustments without changing the
shared adapter schema. The low-level Qwen adapter still has its original line/total
check; disagreement triggers a fresh image read in the demo. See the
[Streamlit guide](../../../../../frontend/STREAMLIT_DEMO.md) for formats, limits,
configuration, memory retention, testing and remaining quality evaluation.

FPT Cloud is also supported: set `FPT_API_KEY`,
`QWEN_BASE_URL=https://mkp-api.fptcloud.com/v1`, and
`QWEN_MODEL=Qwen2.5-VL-7B-Instruct`. Requests explicitly disable streaming.
The adapter accepts both standard completions and FPT's documented
`{code, message, data}` response envelope. See the
[FPT model API example](https://marketplace.fptcloud.com/en/models/qwen2.5-vl-7b-instruct).
Validation errors expose only known field paths and locally generated messages,
never rejected values, response contents, or credentials. Completions cut off
by the token limit produce a separate `truncated` error.

Install from the repository root:

```powershell
python -m pip install -r backend/requirements-cloud-vlm.txt
```

Supply the appropriate provider key through the environment, or pass `api_key=` (a string or
Pydantic SecretStr) from your configuration. No key enables mock mode. Adapters
also read local `backend/.env` or repository-root `.env` when no environment
key is set; these files are ignored by Git. An explicitly set environment
variable, including an empty value, takes precedence over local dotenv files.
Tests automatically enable mock mode even if a key is present, unless the constructor
explicitly uses `test_mode=False`. Tests that exercise cloud mode use HTTP
doubles. `is_mock` exposes the current mode.
An explicit empty key disables cloud calls regardless of the environment.

Receipt extraction is asynchronous. Each request has a provider HTTP timeout
and an outer asyncio deadline. Both default to 15 seconds. Call `aclose()`
when the adapter is no longer needed to release client resources.

From `backend/`:

```python
from pathlib import Path
from app.infrastructure.ai.cloud_vlm.schemas import ReceiptExtractionResult
from app.infrastructure.ai.cloud_vlm.client import QwenVLMReceiptExtractor


async def inspect_receipt() -> ReceiptExtractionResult:
    extractor = QwenVLMReceiptExtractor()
    try:
        result = await extractor.extract_receipt(Path("receipt.jpg").read_bytes())
        return result
    finally:
        await extractor.aclose()
```

`extract_receipt` returns `ReceiptExtractionResult`. The protocol method
`await extract(image, mime_type)` returns vendor-neutral `ReceiptData`, retaining
items, category, confidence, and arithmetic validity so the application can
request confirmation. The receipt route awaits `IngestReceipt.draft`, which
calls `IngestReceipt.execute` to extract the image. Domain and application
layers do not import SDKs or Pydantic schemas. Accepted images are nonempty
bytes with JPEG, PNG, or WebP MIME types.

Arithmetic is computed only in Python:

```text
items_sum = sum(quantity * price)
valid = nonempty items and abs(items_sum - total_amount) * 20 <= total_amount
```

The denominator is the printed total. A difference exactly equal to 5% is valid.
Nonempty zero-price items with a zero total are valid; no items is always invalid.
Valid extractions receive confidence 0.95; all other arithmetic results receive
0.60. Model-provided confidence and arithmetic flags are overwritten. A total
is not altered to force agreement. The mock receipt is visibly labeled MOCK.
Live transport failures, rate limits, malformed JSON, or schema violations raise
`CloudVLMError`; they never produce a fabricated receipt. Application workers may
enqueue/retry those failures according to their task policy.

Run unit tests and lint from the repository root:

```powershell
python -m pytest -c tests/pytest.ini tests/test_cloud_vlm.py tests/test_qwen_vlm.py -q
python -m ruff check --config backend/pyproject.toml backend/app/infrastructure/ai/cloud_vlm tests/test_cloud_vlm.py
```

Tests use AsyncMock clients and synthetic responses. No live provider requests or
real API credentials are required. They validate the HTTP call contracts and local
logic; actual receipt extraction quality requires real images and a live model.
