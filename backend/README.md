# Kakeibo Backend

FastAPI and Celery foundation for the Kakeibo finance app. Flutter remains in
`../frontend`; this project owns HTTP endpoints and background jobs.

## Deploy v1

Xem [hướng dẫn phát hành APK](../docs/release-v1.md) và
[triển khai Docker Compose trên VPS](../deploy/vps/README.md).
Caddy chuyển tiếp HTTPS tới API ở cổng 8000.

## Classifier dataset preparation

Taxonomy, annotation rules and grouped train/validation/test preparation are
documented in [DATA_TAXONOMY_AND_ANNOTATION.md](../docs/DATA_TAXONOMY_AND_ANNOTATION.md).
The preparation CLI only needs the Python standard library; it does not train
models or modify the source CSV. Use `--dataset-dir` in `scripts/train_classifier_lora.py`
for verified fixed splits. See the [Model 1 setup guide](app/infrastructure/ai/classifier/README.md).

## Model runtime and latency

[Sơ đồ trước–sau cho Model 1, 3 và 4](../docs/_shared/d2-architect/model-runtime-changes.svg)
([PNG](../docs/_shared/d2-architect/model-runtime-changes.png),
[nguồn D2](../docs/_shared/d2-architect/model-runtime-changes.d2)).

Models 1 and 3 share one text/voice ingestion capability while retaining separate
ASR and classifier adapters. Model 4 remains independent. See
[ADR 0008](../docs/adr/0008-shared-ingestion-model-runtime.md) for lifecycle and scope.

Android quick input also exposes `POST /api/v1/ingestion/receipt` (see #102).
Send the user's bearer token and raw JPEG/PNG/WebP bytes with matching
`Content-Type`; maximum 8 MiB / 20 megapixels / one frame. Configure the existing
Qwen provider and key in `~/kakeibo/.env` on the VPS, or in
`backend/.env` for a local backend. Missing configuration returns 503,
invalid images 422, unsupported formats 415 and oversized bodies 413. The
response uses the text endpoint's `drafts` shape with `source: "QWEN"` and
optional `occurred_on` (YYYY-MM-DD). One receipt is one expense draft using its
printed VND total. This endpoint never writes transactions or stores uploaded
images. Flutter uses on-device ASR for voice, then automatically sends the
transcript through the text endpoint; audio is not uploaded. Model 3/4 media
fallback remains outside this integration.

The API warms its local classifier before serving by default. Inspect
`GET /ready/ai` for startup warm-up status and timings; `/health` remains liveness.
Missing optional model dependencies keep CRUD running and report AI readiness 503.
The current Docker image does not bundle ML dependencies/checkpoints: local model
serving needs the corresponding classifier requirements and prepared local weights.
Warm-up does not download them or call Gemini/Qwen.

```dotenv
CLASSIFIER_WARMUP=true
CLASSIFIER_LORA_MERGE=false
# Optional; benchmark on the actual host before choosing:
# CLASSIFIER_CPU_THREADS=2
```

Merge is opt-in and affects only the in-memory LoRA serving model. Set it true
and restart to compare. Each API worker has its own model; measure RAM
and throughput before adding workers. Inference within a worker is serialized;
`asyncio.to_thread` keeps the event loop free but does not add CPU capacity.

From the repository root, using the environment with your ML dependencies:

```powershell
.\.venv\Scripts\python.exe backend/scripts/benchmark_inference.py --runs 30
.\.venv\Scripts\python.exe backend/scripts/benchmark_inference.py --merge --runs 30
.\.venv\Scripts\python.exe backend/scripts/benchmark_inference.py --threads 2 --concurrency 4
# Optional real recording:
.\.venv\Scripts\python.exe backend/scripts/benchmark_inference.py --audio D:/samples/voice.wav
```

Use a fresh process for each comparison. The benchmark never calls cloud APIs,
changes checkpoints or writes financial data. Warm p50/p95 includes inference-lock
waiting but excludes executor backlog and HTTP/network/upload time. Concurrent
throughput is a local smoke measurement, not a production capacity estimate.

## Requirements

- Python 3.12 or newer
- Docker Desktop with Docker Compose (for the local Redis service)

## Local setup (PowerShell)

From this directory, use uv to select Python 3.12 even when the default
interpreter is older. With the Windows Python Launcher and Python 3.12
installed, `py -3.12 -m venv .venv` also works. Reuse an existing environment
only after checking its Python version.

```powershell
uv venv --python 3.12 --seed .venv
.\.venv\Scripts\Activate.ps1
python --version
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
if (-not (Test-Path -LiteralPath .env)) { Copy-Item -LiteralPath .env.example -Destination .env }
```

`backend/.env` is only for running the backend on this machine. A standard
Android launch uses the shared VPS API without reading this file. Compare
variable names with [the template](.env.example) when updating an existing
checkout. Keep a single entry per name. The VPS uses its own
[environment template](../deploy/vps/.env.example) outside the checkout.
Set `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` to the same project used by
Flutter. These settings are required for finance endpoints; `/health` still works
without them. Use a publishable key (or legacy anon key), never a service role key.

For a new Supabase project, start with `../frontend/supabase/schema.sql`, then
apply the migrations below in order. The first migration checks wallet and
category ownership before the balance trigger executes.
Existing users need an account in `public.accounts`. The base
schema creates a cash account when a new user signs up.

### Apply the migrations

Migrations are not applied automatically. The budget engine and chat agent
start with these two migrations and also depend on later changes.

- `supabase/migrations/202611010001_budget_plan_engine.sql` — the plan tables,
  the RLS policies and the `rebalance_plan` RPC (ADR 0009), closed to every
  client by `202612060001_close_rebalance_plan.sql` (ADR 0016).
- `supabase/migrations/202611010002_chat_agent_slots.sql` — the server-side
  slots and the tool-call trace (ADR 0010).

Use a direct PostgreSQL connection from a dedicated administration shell.
SQL Editor runs are not recorded in the migration journal. Keep the connection
string out of everyday configuration. The migration scripts check `backend/.env`
and the repository root `.env` before the process environment. Remove any
`DATABASE_URL` entries from those files before selecting a target in the shell.
Verify the project in the Supabase Dashboard and use its connection string
with the password URL-encoded. In PowerShell 7, the following prompt masks
the connection string and keeps it out of command history.

`apply_migrations` and `check_function_drift` connect with psycopg, which is
pinned in the dev requirements, not in `requirements.txt`:

```powershell
python -m pip install -r requirements-dev.txt
$env:DATABASE_URL = Read-Host 'PostgreSQL connection string' -MaskInput
try {
    python -m scripts.apply_migrations --check
} finally {
    Remove-Item -LiteralPath Env:DATABASE_URL -ErrorAction SilentlyContinue
}
```

For a reviewed migration, use the same temporary environment and replace the
check inside `try` with `python -m scripts.apply_migrations --only <filename.sql>`.
Omitting both flags applies every migration. Do not replay the entire history
on a populated database.

`--check` only reads the database. It checks the public tables, columns and
exact function signatures listed in `scripts/apply_migrations.py`. Update
those lists when a migration changes the API's database contract.
It also compares local SQL filenames with the versions recorded in
`supabase_migrations.schema_migrations`, or with the local demo's filename
journal when the Supabase journal is absent.

- `[MISSING]` means the expected object is absent or invisible to this role.
- `[PENDING]` means the journal has no entry for that file. Check whether its
  SQL was already run manually before applying it again.
- `[UNKNOWN]` means history could not be verified. Check the connection role
  and the journal before assuming a migration is missing.

The check exits with status 1 if any of these conditions occur. A successful
check confirms object presence and history, without comparing function bodies,
permissions or data. Use `check_function_drift` for function differences.
Applying SQL with this script still requires recording the version separately
as described below.

Without the migrations the chat still answers, but the collected slots and
the tool trace are dropped, and `/api/v1/budget-plans` answers 503.

The plan tables become read-only to clients in two steps (ADR 0017). An API
older than that change writes them directly, so apply them around the deploy,
not with the rest:

```powershell
python -m scripts.apply_migrations --only 202612060002_budget_plan_write_rpcs.sql
# deploy the API that calls create_budget_plan, then:
python -m scripts.apply_migrations --only 202612060003_plan_tables_read_only.sql
```

### Track migrations with the Supabase CLI

Until 2026-11-24 every migration was pasted into the SQL editor, so
`supabase_migrations.schema_migrations` did not exist and a migration edited
after it ran (B15) or never run at all (B16) went unnoticed. The history is now
kept by the Supabase CLI. The commands below were run with CLI 3.3.0 from the
repository root. Two details of this version matter:

- Every command targets the **local** database unless `--remote` is given.
  `--linked` is deprecated and will be removed in v4.
- The `supabase/` folder lives under `backend/`, hence `--workdir backend`.
  The 12-digit version prefixes are accepted as they are.

Link the project once per machine. It asks for the database password and
writes `backend/supabase/.temp/`, which is ignored by git:

```powershell
npx --yes supabase@3.3.0 login
npx --yes supabase@3.3.0 link --workdir backend --project-ref <project-ref>
npx --yes supabase@3.3.0 migration list --workdir backend --remote
```

Apply a new migration with `apply_migrations`, then record it:

```powershell
cd backend
python -m scripts.apply_migrations --only 202612060001_close_rebalance_plan.sql
cd ..
npx --yes supabase@3.3.0 db push --workdir backend --remote --dry-run
npx --yes supabase@3.3.0 migration repair --workdir backend --remote --status applied 202612060001 --yes
```

`db push` is used only with `--dry-run`, to list the versions still pending.
The CLI connects through a temporary login role it creates for the run, while
`apply_migrations` runs as the `DATABASE_URL` role (`postgres`). The loop in
202611230001 changes the default privileges of each role the migrating user
can act for, and new functions are owned by that user. A different role can
therefore leave a different result. Mark a version as applied only after
its objects are visible in the catalog. `--yes` is needed because the CLI
does not prompt when stdout is not a terminal.

`supabase db diff --remote` cannot detect drift here yet. Its shadow database
is built from `supabase/migrations` alone, and the base schema lives in
`frontend/supabase/schema.sql`. With CLI 3.3.0 it fails on the first file with
`relation "public.transactions" does not exist`.

Detect function drift with `scripts/check_function_drift.py` instead. For
every `public` function not owned by an extension, it compares md5 and length
of the body, SECURITY DEFINER, `proconfig` and EXECUTE for `anon`,
`authenticated` and `service_role` between a reference database and the target
(`DATABASE_URL` by default). Functions owned by an extension come from the
platform, so they are skipped and the report only prints how many there are.
Function setting values other than `search_path` are shown as a sha256
prefix. Any difference exits 1. Build the reference from the e2e `migrate` stack, which
applies `schema.sql`, every migration and the catalog checks in
`tests/backend-e2e/sql/`. Publish its database port on loopback with an
override file kept outside the repository:

```yaml
# ref-override.yaml
services:
  db:
    ports:
      - "127.0.0.1:54329:5432"
```

```powershell
cd tests/backend-e2e
python docker/generate_env.py
docker compose --project-name project1-drift-ref --env-file .env.ci -f compose.yaml -f <path>/ref-override.yaml up --exit-code-from migrate migrate
docker compose --project-name project1-drift-ref --env-file .env.ci -f compose.yaml -f <path>/ref-override.yaml up -d --wait db
cd ../../backend
python -m scripts.check_function_drift --reference-url "postgresql://supabase_admin:<TEST_DB_PASSWORD from .env.ci>@127.0.0.1:54329/postgres"
```

The SQL files are checked out with LF endings (`.gitattributes`). A checkout
with CRLF would put a carriage return into every function body of the
reference and report all of them as different. Remove the stack afterwards
with `docker compose --project-name project1-drift-ref down --volumes`.

### Qwen cho hóa đơn và Gemini cho chat, nhập liệu

Khi pull code mới, bổ sung các biến còn thiếu từ `.env.example` vào `.env`.
Giữ nguyên cấu hình Supabase, Redis và CORS đang dùng.

```dotenv
# Qwen: bóc tách ảnh hóa đơn qua FPT Cloud
FPT_API_KEY=
QWEN_BASE_URL=https://mkp-api.fptcloud.com/v1
QWEN_MODEL=Qwen2.5-VL-7B-Instruct

# Gemini cho chat và nhập giao dịch
GEMINI_API_KEY=
GEMINI_MODEL=gemini-3.8-flash
GEMINI_INPUT_MODEL=gemini-3.5-flash-lite
GEMINI_AUDIO_MODEL=gemini-3.5-flash-lite
GEMINI_RECEIPT_MODEL=gemini-4-hydrogen
# Chat hỏi model này một lần khi model chính quá tải, quá giờ, không có hoặc
# hết hạn mức. Để trống thì không dùng model dự phòng.
GEMINI_FALLBACK_MODEL=gemini-3.6-flash
```

Điền `FPT_API_KEY` từ tài khoản [FPT Cloud Marketplace](https://marketplace.fptcloud.com/en/models/qwen2.5-vl-7b-instruct)
và tạo `GEMINI_API_KEY` tại [Google AI Studio](https://aistudio.google.com/apikey).
Không điền key thật vào `.env.example`. Khi thiếu khóa FPT, API hóa đơn
trả 503. Biến AI của tiến trình, kể cả giá trị rỗng, được ưu tiên hơn `.env`.
Khởi động lại tiến trình sau khi sửa cấu hình.

Cài các thư viện cloud AI từ thư mục `backend/`:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-cloud-vlm.txt
```

Adapter AI tự đọc `backend/.env` khi chạy local. Có thể thử qua demo Streamlit
`frontend/app.py` sau khi cài `frontend/requirements-demo.txt`, từ thư mục gốc:

```powershell
.\backend\.venv\Scripts\python.exe -m pip install -r frontend/requirements-demo.txt
.\backend\.venv\Scripts\python.exe -m streamlit run frontend/app.py
```

Cấu hình này phục vụ adapter, demo và API nhập văn bản
`POST /api/v1/ingestion/text`. API yêu cầu Supabase access token, trả danh sách
giao dịch nháp và không ghi vào database. Tối đa 5 khoản mỗi lần; có thể bỏ dấu
phẩy khi mỗi khoản có nội dung và số tiền, ví dụ `cơm 30k momo sửa xe 100k tiền mặt`.
Các câu tổng tiền, giảm giá hoặc khoảng giá vẫn cần kiểm tra để tránh ghi trùng.
Model local được ưu tiên khi có checkpoint/cache. Quy tắc ngữ nghĩa gán các
khoản quen thuộc vào danh mục hiện có ngay cả khi cloud lỗi (source `RULES`,
không hiển thị như độ tin cậy của model). Các khoản chưa rõ được gửi Gemini
trong một batch, chọn cả loại thu/chi và danh mục; `GEMINI_INPUT_MODEL` mặc định
`gemini-3.5-flash-lite`, độc lập model chat, timeout 20 giây.
Số tiền luôn được chuẩn hóa bằng Python, không giao LLM tính số tiền, số dư
hoặc dự báo. Chỉ các khoản chưa thể phân loại mới yêu cầu chọn danh mục.
Phong bao tự theo danh mục đã chọn. Ví ghi rõ trong câu phải khớp ví hiện có;
ví dụ chưa có MoMo thì ứng dụng yêu cầu chọn ví, không tự đổi thành tiền mặt.
Flutter gửi tên danh mục thu/chi hiện có để Gemini chọn đúng nhãn của bạn;
schema giới hạn kết quả trong các tên đã gửi. Khi lưu, API giao dịch vẫn kiểm
tra danh mục/ví và quyền sở hữu qua Supabase, không dùng ID do LLM sinh ra.

Flutter: nhấn **+ → Nhập nhanh AI**, gõ hoặc nói, nhấn **Phân tích**, kiểm tra
từng thẻ rồi **Xác nhận & Lưu vào Sổ Thu Chi**. Có thể sửa số tiền, ngày, ví,
danh mục hoặc vuốt bỏ khoản. Ngân sách dùng dữ liệu đang lưu; danh mục ghi nhớ
được giới hạn theo người dùng và chỉ ghi nhớ sau khi lưu thành công. Nếu một
yêu cầu lưu bị mất kết nối, kiểm tra sổ trước khi nhập lại để tránh lưu trùng.

Model 1 và nhận dạng giọng nói offline không cần hai API key này.
Demo Streamlit có luồng fallback riêng cho văn bản, âm thanh và ảnh.
Xem [tài liệu adapter Model 4](app/infrastructure/ai/cloud_vlm/README.md).

### Chuẩn bị giọng nói Android offline

Từ thư mục gốc, chuẩn bị model và đóng gói asset trước khi build APK:

```powershell
.\backend\.venv\Scripts\python.exe backend/scripts/download_asr_model.py
.\backend\.venv\Scripts\python.exe frontend/scripts/prepare_voice_assets.py
```

Script tải kiểm tra kích thước/SHA256; script đóng gói kiểm tra lại trước khi cài asset.
Xem [hướng dẫn Model 3](../docs/MODEL3_SETUP.md) cho repo private và cách phát hành.
Model tải một lần lúc chuẩn bị; ứng dụng phiên âm tiếng Việt trên thiết bị
bằng sherpa-onnx, không tải âm thanh lên backend. Bấm **Nói nhanh**, cấp quyền
micro, chờ thông báo micro đã bật và thanh âm lượng rồi nói tối đa 20 giây.
Ngừng nói khoảng 2 giây hoặc bấm **Dừng ghi âm** để phiên âm. Văn bản có thể sửa
trước khi nhấn Phân tích. Chuyển app sang nền sẽ dừng thu âm.
Web vẫn hỗ trợ nhập văn bản; giọng nói offline ở bản này dành cho Android.
Trên Android Emulator, bật **Extended Controls → Microphone → Virtual microphone
uses host audio input** (hoặc `adb emu avd hostmicon`). Nếu thanh âm lượng không
chuyển động, kiểm tra đầu vào micro Windows và quyền micro. Hộp thoại cấp quyền
không hủy phiên ghi âm; khi ứng dụng thật sự xuống nền thì phiên bị hủy.

Để chạy backend cho điện thoại cùng mạng Wi-Fi, từ `backend/`:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Từ `frontend/`, thay địa chỉ ví dụ bằng IP LAN của máy chạy backend:

```powershell
flutter run -d <android-device-id> --dart-define=API_BASE_URL=http://192.168.1.10:8000
```

APK debug mặc định gọi VPS. Chỉ khi thử backend riêng mới truyền
`--dart-define=API_BASE_URL=http://10.0.2.2:8000` cho Android Emulator
hoặc IP LAN cho điện thoại thật. Với Docker
Compose, `GEMINI_API_KEY`, `GEMINI_MODEL` và `GEMINI_FALLBACK_MODEL` được chuyển
vào container API. Trên VPS, cập nhật `~/kakeibo/.env` rồi tạo lại container API
theo [hướng dẫn triển khai](../deploy/vps/README.md). Mỗi lượt chat ghi model đã trả lời vào log và vào cột
`ai_chat_messages.model_name` (migration `202612090001`); trước khi áp migration,
API vẫn lưu tin nhắn, chỉ bỏ tên model.

For the remaining management modules, also apply
[the management guards](supabase/migrations/202610030002_management_guards.sql)
in the SQL editor after the transaction guard. This migration validates foreign
references, protects used accounts/categories from deletion, and synchronizes
the profile total when a wallet balance or inclusion setting changes. It also
recalculates existing profile totals from included accounts. Review that balance
recalculation before applying it to a populated project.

## Run the API and worker

Start Redis with `docker compose up redis`, then in separate terminals run:

```powershell
python -m fastapi dev app/main.py
python -m celery -A app.workers.celery_app:celery_app worker --loglevel=INFO
```

The API liveness endpoint is `GET http://127.0.0.1:8000/health`. It reports
only whether the API process is responding; it does not probe Redis or Supabase.

Alternatively, start the complete local stack with:

```powershell
docker compose up --build
```

Compose exposes the API on port `8000` and Redis on `6379`. Its health check
waits for Redis before starting the API and worker; `/health` checks only the
API process.

The API service in `backend/compose.yaml` reads FPT/Qwen and Gemini settings
from the Compose environment. The worker receives neither provider key.
For the isolated demo on port 18000 with local Supabase and optional CPU
inference, follow the [local demo instructions](../dev/local/README.md).

Compose builds the API and worker from the current source on `docker compose up`
(`pull_policy: build`, use Docker Compose v2 from Docker Desktop). Build cache
keeps unchanged layers fast; a BuildKit pip cache also retains downloads across
dependency installation retries without including them in the final image.
Source is copied into the image; it is not mounted or reloaded live.
Docker installs only prebuilt wheels verified with SHA-256 hashes from
`requirements-docker.txt`. This Linux/Python 3.13 lock preserves the runtime
versions in `requirements.txt` and includes platform-specific dependencies.
Refresh it from the repository root after changing runtime pins:

```powershell
uv pip compile backend/requirements.txt --generate-hashes --no-header --no-annotate --python-version 3.13 --python-platform x86_64-unknown-linux-gnu --output-file backend/requirements-docker.txt
```

After pulling or editing code, run this from `backend/`:

```powershell
docker compose up --build -d --wait
docker compose logs --tail 50 api
```

Starting/restarting an existing container in Docker Desktop does not rebuild its
image. An old image may report `/health` as OK while returning 404 for newer
routes. Open `http://localhost:8000/openapi.json` and check that it contains
`/api/v1/transactions`, `/api/v1/manage/categories` and `/api/v1/ingestion/text`.
A request to a protected route without a token should return 401, not 404.
For Flutter web, an OPTIONS preflight from `http://localhost:5173` should return
200 with the matching `Access-Control-Allow-Origin` header.

Stop any locally running Uvicorn process using port `8000` before starting the
Docker API. Set Flutter's `API_BASE_URL` to `http://localhost:8000` (Android
emulator: `http://10.0.2.2:8000`), without an `/api/v1` suffix.

## Checks

For a clean run on Windows, follow the [A8 setup](../README.md#kiểm-thử-a8-trên-windows).
For an activated Python 3.12+ environment in `backend/`, install both the
development and classifier dependencies before running the complete suite.
The API setup above installs only the development requirements.

```powershell
python -m pip install -r requirements-dev.txt -r requirements-classifier.txt
```

```powershell
python -m pytest
python -m ruff check .
python -m ruff format --check .
python -m pip check
```

To measure coverage across all application modules:

```powershell
python -m coverage run --branch --source=app -m pytest
python -m coverage report
python -m coverage json -o .coverage.summary.json
python ../tests/backend-e2e/docker/check_branch_coverage.py .coverage.summary.json
```

The report total combines statement and branch coverage. The
[CI check](../tests/backend-e2e/docker/check_branch_coverage.py) requires
**branch coverage strictly greater than 90%**. It divides `covered_branches`
by `num_branches` in the JSON totals before rounding. Exactly 90% fails.
Unit tests use temporary configurations and mocks. They need no provider
credentials or downloaded model weights.

Runtime packages are constrained in `requirements.in` and pinned in
`requirements.txt`. Development tools are declared in `requirements-dev.in`
and pinned in `requirements-dev.txt`.

## Layer boundaries

- `app/api`: HTTP routing, transport validation, and dependency wiring.
- `app/application`: use cases and orchestration.
- `app/domain`: business entities and repository contracts.
- `app/infrastructure`: settings and external service adapters.
- `app/workers`: Celery application and task entry points.

The worker does not read or write user data. Transaction CRUD runs synchronously
in the API; the database updates wallet/profile balances using its existing trigger.

## Transaction CRUD

All `/api/v1` routes require `Authorization: Bearer <Supabase access token>`.
The API validates the token using Supabase Auth and forwards it to PostgREST so
RLS applies. A new SDK client is created per request.

| Method | Route | Result |
|---|---|---|
| GET | `/api/v1/transactions?limit=30&offset=0` | `{items, total, limit, offset}` |
| POST | `/api/v1/transactions` | Created transaction, HTTP 201 |
| GET | `/api/v1/transactions/{id}` | Transaction detail |
| PATCH | `/api/v1/transactions/{id}` | Updated transaction |
| DELETE | `/api/v1/transactions/{id}` | HTTP 204, empty body |
| GET | `/api/v1/accounts` | Active wallets owned by the caller |
| GET | `/api/v1/categories` | System and caller categories |
| GET | `/api/v1/overview` | Current balance and current UTC month income/expense |
| GET | `/api/v1/month-end-forecast` | Month-end balance, daily spendable, estimate/negative flags and every input, by formula (ADR 0022) |

Example create body:

```json
{
  "amount": "45000.00",
  "transaction_type": "expense",
  "account_id": 1,
  "category_id": 5,
  "raw_description": "Cà phê sáng",
  "transaction_date": "2026-10-03T08:30:00+07:00"
}
```

Use actual wallet/category IDs from the lookup routes. Amounts use exact Decimal
validation (`DECIMAL(15,2)`) and are returned as strings. Date values must include
a timezone; omitted create dates use the current UTC time. `PATCH` only changes
supplied fields; explicit `null` clears optional fields. Owner, ID and metadata
fields cannot be supplied by clients. Transfers require distinct source and
destination wallets and no category. A category must match income/expense type.

Missing/invalid tokens return 401; hidden or missing transactions return 404;
validation failures return 422. An update interrupted by another modification
returns 409. External service failures return 503 without leaking provider errors.
The list limit is 1–100; `transaction_type` is an optional filter.

Swagger UI: `http://127.0.0.1:8000/docs`. Use **Authorize** with a signed-in user's
access token to exercise protected endpoints. Local automated API tests use a
mock HTTP transport for Supabase and do not modify a live project.

For Postman, open the local collection and copy the environment template from
[`../postman`](../postman/README.md).
The Vietnamese guide covers Supabase login, automatic token storage, transaction
CRUD and management requests. Sample environment files contain no credentials.

Opening `http://127.0.0.1:8000/` redirects to Swagger. Registration and login
currently run through the Flutter Supabase Auth SDK, not FastAPI routes;
`/register` and `/api/v1/auth/register` are not defined in this API.

If registration fails, inspect the Flutter console line `Supabase Auth failed`
for its HTTP status and provider error code. No passwords or access tokens are
logged. In Supabase, enable the Email provider and allow new user signups.
When email confirmation is enabled, registration does not immediately create a
session: confirm the email before signing in. If the confirmation link opens
the wrong site or returns 404, set **Authentication → URL Configuration → Site
URL** to your Flutter web origin (for example `http://localhost:5173`) and add
the matching allowed redirect URL. It should point to Flutter, not the API.

`over_email_send_rate_limit` means the project has exhausted its Auth email
quota, even if this user is registering for the first time. The built-in sender
also restricts delivery to organization team addresses; other recipients may
receive `email_address_not_authorized`. Configure custom SMTP for public users
and review **Authentication → Rate Limits**. For development-only testing,
disabling **Confirm email** removes the confirmation step and treats signup
emails as verified; keep confirmation enabled when email ownership matters.
See [Supabase Auth rate limits](https://supabase.com/docs/guides/auth/rate-limits)
and [custom SMTP](https://supabase.com/docs/guides/auth/auth-smtp).

## Test Flutter against a separate local API

For normal app runs, use [Kakeibo - VPS](../README.md). The examples below
override the API for local backend testing. Keep the Flutter and API Supabase
settings on the same isolated test project.

```powershell
cd ../frontend
flutter run -d chrome --web-port=5173 --dart-define=API_BASE_URL=http://localhost:8000
```

The backend allows `localhost:5173` and `127.0.0.1:5173` by default. For other
web origins, set `CORS_ORIGINS` to a JSON array in `.env`. On the Android emulator,
use `--dart-define=API_BASE_URL=http://10.0.2.2:8000`; debug builds allow local HTTP.
Production mobile builds need an HTTPS API URL. Compose forwards Supabase and
CORS settings from `.env` to the API container.

Nếu Android build dừng với `What went wrong: 25.0.3`, kiểm tra Java mà Flutter
đang dùng bằng `flutter doctor -v`. Cấu hình Gradle hiện tại chạy được với JDK 17.
Trên máy đã có JDK 17, chọn thư mục cài đặt bằng
`flutter config --jdk-dir="<đường dẫn JDK 17>"`, rồi khởi động lại IDE.
Với giả lập đã mở, chạy từ `frontend/`:

```powershell
flutter run -d emulator-5554 --dart-define=API_BASE_URL=http://10.0.2.2:8000
```

Giữ backend chạy ở cổng 8000 trong lúc thử. `GET http://localhost:8000/health`
phải trả `{"status":"ok"}`.

Android project tắt Kotlin incremental compilation để tránh lỗi
`this and base files have different roots` khi Pub cache ở ổ C: và repo ở ổ D:.
Thay đổi này chỉ ảnh hưởng thời gian biên dịch Kotlin.

Sign in (or register and confirm email) from the ledger prompt or Settings.
Use the add button to create, tap a ledger row to view/edit, and confirm deletion
from the detail screen. The form supports selecting a wallet, category and date.
Successful changes reload the ledger; errors are shown without demo-data fallback.

Implementation references: [Supabase token validation](https://supabase.com/docs/reference/python/auth-getuser),
[Supabase Flutter password login](https://supabase.com/docs/reference/dart/auth-signinwithpassword),
and [Flutter HTTP networking](https://docs.flutter.dev/cookbook/networking/fetch-data).

## Remaining modules: CRUD management

Open **Cài đặt → Quản lý tài chính** in Flutter. Each module has a paginated list,
detail/edit form, create action and deletion confirmation. System categories
are read-only. Profiles support reading and editing; Supabase Auth owns their
creation and deletion. The admin-only connection-test table `public.notes`
is excluded. [Client privileges](supabase/migrations/202612130001_client_privileges.sql)
preserve signed-in access under RLS, including guests. The `notes` fields
on goals and loans remain available to their owners.

The API uses a fixed resource registry, schema validation in the domain layer,
reference checks in the application layer and user-scoped Supabase repositories.
Existing `/accounts`, `/categories`, `/overview` and transaction routes retain
their contracts. Management requests require the same Supabase access token.

| Resource | Module |
| --- | --- |
| `accounts` | Wallets, bank accounts and credit cards |
| `categories` | Personal categories and parent hierarchy |
| `tags` | Personal tags |
| `transaction_tags` | Transaction/tag associations |
| `budgets` | Monthly category, pillar or overall budgets |
| `saving_goals` | Savings goals |
| `debts_loans` | Debts and loans |
| `recurring_transactions` | Recurring transaction schedules |
| `cashflow_forecasts` | Saved forecast records |
| `cashflow_alerts` | Alerts and read/resolved state |
| `ai_consultations` | Saved consultation records |
| `ai_chat_sessions` | Conversation sessions |
| `ai_chat_messages` | Messages in owned conversations |
| `profile` | Own profile and stored preferences |

Routes (relative to `/api/v1/manage`):

| Method | Path | Result |
| --- | --- | --- |
| GET | `/resources` | Available modules and input JSON schemas |
| GET | `/{resource}?limit=30&offset=0` | `{items,total,limit,offset}`; limit 1–100 |
| POST | `/{resource}` | Created record, HTTP 201 (except profile) |
| GET | `/{resource}/{key}` | Detail |
| PATCH | `/{resource}/{key}` | Update supplied fields; nullable fields accept null |
| DELETE | `/{resource}/{key}` | HTTP 204 (except profile) |

Keys are positive numeric IDs. For `transaction_tags`, use
`{transaction_id}:{tag_id}`, for example `/transaction_tags/12:3`.
Use `/profile/me` for profile detail/update. Client-supplied owners, IDs and
timestamps are rejected. Decimal amounts accept strings to preserve precision.
Swagger documents a separate typed create/update contract for every module.

Example budget POST `/api/v1/manage/budgets`:

```json
{
  "month_year": "2026-10-01",
  "pillar": "needs",
  "limit_amount": "5000000.00",
  "alert_threshold_percent": 80
}
```

Deleting a used wallet/category returns 409. Archive wallets instead, or remove
their references first. Deleting a tag removes its associations; deleting a
conversation also deletes its messages. These cascades are shown in Flutter's
confirmation dialog. Category type changes are blocked while referenced.

This implements CRUD for saved records. Automatic recurring execution, AI model
inference, AI chat generation, notification delivery and applying stored profile
preferences to device features are separate features. Savings/debt progress
changes do not create wallet transactions. After wallet edits, pull to refresh
the ledger to reload totals.

Flutter edits the optional note within consultation/message context while
preserving other stored context fields. The API supports the full context object.

## Java integration and API E2E tests

The Docker-only Java suite lives in [`tests/backend-e2e`](../tests/backend-e2e/README.md).
GitHub Actions builds this backend and starts disposable Supabase Auth, PostgREST
and PostgreSQL containers with the actual application schema and migrations.
Tests use real user tokens and verify CRUD, financial balances and user isolation.
Run it by pushing relevant changes or using the **Backend Java E2E** workflow;
no local backend, Maven installation or production Supabase credentials are needed.

The Java suite exposed a category-trigger name collision. Apply
`supabase/migrations/202610060001_management_category_parent_guard.sql` after
the earlier migrations on existing databases. CI applies it automatically to
its disposable database. Paginated API collections return an empty `items` list
and the filtered, user-scoped `total` when the offset exceeds the last record.
