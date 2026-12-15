# Kakeibo Zen — Quản lý tài chính cá nhân

Tên đề tài gốc (17): **Hệ thống Quản lý Tài chính Cá nhân Dự báo Dòng tiền Thông minh**
(AI-driven Cash Flow Forecasting & Financial Management).

Dự án gồm ứng dụng Flutter, backend FastAPI và demo AI độc lập bằng Streamlit.
Ứng dụng quản lý thu/chi theo phương pháp Kakeibo, ngân sách, ví và các kế hoạch
cá nhân. AI hỗ trợ tạo nháp giao dịch từ văn bản, giọng nói và ảnh hóa đơn.

## Chạy ứng dụng Android với VPS và Supabase Cloud

**Kakeibo - VPS** là cấu hình chạy chung của nhóm. Flutter đăng nhập vào
Supabase **Pro** và gọi [API Kakeibo trên VPS](https://kakeibozen.duckdns.org/docs).
Chỉ cần Internet, Flutter, Android SDK và thiết bị Android. Bạn có thể để
Docker tắt và giữ nguyên `backend/.env`.

Khi build Android, Gradle tự đóng gói [PhoWhisper](docs/MODEL3_SETUP.md)
để ghi âm và phiên âm ngay trên máy. Lần đầu có thể cần tải khoảng 104 MB
từ GitHub Releases. Các tệp model nằm ngoài Git.

1. Cài extension **Flutter** của Dart Code. Mở thư mục gốc repo bằng VS Code.
2. Chạy `flutter doctor` và `flutter emulators`. Cấu hình VS Code dùng AVD
   `Kakeibo_API_35`. Nếu máy dùng AVD khác, đặt `dart.env.KAKEIBO_AVD` trong
   [settings.json](.vscode/settings.json) thành **Id** của AVD trên máy.
3. Lần đầu, chạy `flutter pub get` trong `frontend/`. Dừng phiên cũ nếu vừa
   chuyển từ demo Docker. Mở `frontend/lib/main.dart`, bấm **Run** của Dart,
   hoặc chọn **Run and Debug → Kakeibo - VPS** rồi nhấn **Ctrl+F5**
   (chạy thường) hay **F5** (debug). Có thể dùng Hot Reload trong phiên chạy.
4. Đăng nhập bằng tài khoản **trong ứng dụng** của môi trường chung. Tài khoản
   Dashboard và tài khoản demo trong `dev/local/runtime/login.json` là riêng.
   Thao tác lưu, sửa, xóa ảnh hưởng dữ liệu thật của tài khoản đang đăng nhập.

Nếu chạy bằng terminal, mở máy ảo hoặc kết nối điện thoại trước. Từ gốc repo:

```powershell
cd frontend
flutter pub get
flutter devices
flutter run -d emulator-5554
```

Thay `emulator-5554` bằng ID thiết bị từ `flutter devices`. Bỏ các tham số
`--dart-define` cũ để dùng VPS mặc định. Nếu kết nối chậm, kiểm tra
[trạng thái API](https://kakeibozen.duckdns.org/health).
[Trạng thái Model 1](https://kakeibozen.duckdns.org/ready/ai) chỉ kiểm tra
PhoBERT và LoRA trên VPS. Mã 503 tại đây không đồng nghĩa toàn bộ API bị lỗi.

Chỉ khi cần dữ liệu giả để kiểm thử độc lập mới dùng [demo Docker](LOCAL_SETUP.md).
Các thay đổi backend trên máy chỉ xuất hiện trên VPS sau khi triển khai.

## Triển khai trên VPS

Xem [cấu hình Docker Compose và hướng dẫn vận hành VPS](deploy/vps/README.md)
để chạy PhoBERT + LoRA trên CPU, kết nối Flutter với API qua HTTPS và khôi phục
phiên bản trước nếu cần.

## Hiện trạng triển khai

| Phân hệ | Chức năng trong mã nguồn hiện tại |
| --- | --- |
| Tài khoản người dùng | Supabase Auth: đăng nhập mật khẩu, đăng ký/xác nhận email, OTP email, khôi phục mật khẩu; khách ẩn danh có UID riêng và có thể liên kết email. |
| Sổ thu chi | Xem, thêm, sửa, xóa giao dịch; chọn ví, danh mục, ngày; hỗ trợ thu, chi và chuyển ví. Trigger PostgreSQL cập nhật số dư. |
| Quản lý tài chính | Quản lý ví, danh mục, thẻ, ngân sách, mục tiêu tiết kiệm, sổ nợ và lịch giao dịch định kỳ. Lưu lịch định kỳ chưa đồng nghĩa tự động tạo giao dịch. |
| Ngân sách và báo cáo | Tổng hợp giao dịch thật theo kỳ, danh mục và trụ cột Kakeibo; xuất XLSX/PDF theo bộ lọc. Chuyển ví không tính vào tổng thu/chi. |
| Kế hoạch chi tiêu động | Backend tính kế hoạch, hạn mức/ngày, sàn sống, mức cảnh báo khoản mua và đề xuất điều chỉnh bằng code tất định; LLM không tự tính tiền. Ghi điều chỉnh qua một RPC PostgreSQL. |
| Trang chủ hội thoại | Trang chủ (`/`) là canvas hội thoại: gọi chào, gợi ý câu hỏi nhanh, khung chat và ô soạn thảo. Backend giữ phiên, slot và trace tool; LLM chỉ trích xuất slot và đề xuất tool. Sổ thu chi chuyển sang route `/ledger`. |
| Cài đặt thiết bị | Giao diện sáng/tối, khóa ứng dụng bằng xác thực thiết bị và nhắc nhập liệu hằng ngày. Tùy chọn lưu cục bộ theo UID; nhắc hằng ngày hỗ trợ Android/iOS/macOS. |
| Nhập nhanh AI | Văn bản và bản phiên âm PhoWhisper trên Android đi qua Model 1 để tạo nháp. Nút Ảnh hóa đơn cho phép chụp hoặc chọn ảnh để Model 4 đọc tổng tiền và ngày qua `/api/v1/ingestion/receipt`. Người dùng kiểm tra, sửa và xác nhận trước khi lưu. |
| Dự báo trong Flutter | Đọc dự báo, cảnh báo và tư vấn đã lưu; cập nhật trạng thái đã đọc/đã xử lý của cảnh báo. |
| Demo AI | Streamlit thử phân loại văn bản, phiên âm và đọc hóa đơn với fallback Gemini cho từng loại đầu vào. |

Lịch sử dự báo, cảnh báo, tư vấn và hội thoại do hệ thống sinh ra được hiển thị
để đọc trong Flutter; ứng dụng không cung cấp CRUD thủ công chung cho các nhóm
này. Backend vẫn giữ các hợp đồng quản lý dữ liệu tương ứng.

Khách ẩn danh vẫn dùng Supabase và backend qua mạng. Phiên âm offline không có
nghĩa phân loại và lưu giao dịch đều chạy offline. Mất phiên khách trước khi liên
kết email có thể khiến dữ liệu không còn truy cập được.

## Kiến trúc và các mô hình AI

Luồng dữ liệu tài chính hiện tại:

```text
Flutter ── đăng nhập / xác minh email ──> Supabase Auth
Flutter ── HTTP + access token ────────> FastAPI ── JWT người dùng ──> Supabase PostgreSQL / RLS
Streamlit ── gọi trực tiếp ───────────> Adapter AI / trọng số local / API cloud
```

Backend tổ chức theo các lớp `domain`, `application`, `infrastructure` và `api`.
Frontend tổ chức theo chức năng trong `frontend/lib/features/`, dùng BLoC/Cubit
cho nhiều luồng trạng thái. Redis/Celery đã có cấu hình nền tảng; hàng đợi xử lý
media theo kiến trúc đích còn cần tích hợp.

Ba tầng vật lý theo [ADR 0004](docs/adr/0004-three-tier-ai-and-modality-fallback.md)
là **thiết bị Flutter**, **backend CPU**, và **cloud GPU/Foundation API**.
Ba phân hệ AI giữ nguyên số hiệu theo [ADR 0019](docs/adr/0019-retire-cashflow-inference.md).

| Mô hình | Vai trò | Cách sử dụng hiện tại |
| --- | --- | --- |
| Model 1 | Phân loại giao dịch tiếng Việt | API và demo dùng chung PhoBERT-base-v2 + LoRA. |
| Model 3 | Phiên âm tiếng nói | PhoWhisper-tiny INT8 qua sherpa-onnx; Android chạy trên thiết bị, Python có adapter riêng cho demo. Transcript dùng được chuyển sang luồng phân loại. |
| Model 4 | Trích xuất hóa đơn | Qwen Document VLM đọc ảnh JPEG/PNG/WebP tối đa 8 MB qua API có xác thực; trả một nháp theo tổng tiền hóa đơn, giữ ngày và cảnh báo cần kiểm tra. |

Khi PhoWhisper nhận ra lời nói, Android chỉ gửi văn bản để phân tích như khi
gõ. Nếu phiên âm lỗi hoặc rỗng, ứng dụng tự gửi bản ghi hợp lệ đến API để
Gemini phiên âm. Văn bản phục hồi vẫn qua Model 1 và quy tắc tách số tiền,
với tối đa một lần gọi Gemini cho cả lượt nhập. Nếu Qwen không đọc được
hóa đơn, API tự thử lại bằng Gemini với ảnh gốc. Tổng tiền hợp lệ nhưng
chưa khớp chi tiết được giữ để kiểm tra. Khi không tạo được nháp, chọn
**Nhập thủ công**. Xem [ADR 0008](docs/adr/0008-shared-ingestion-model-runtime.md).

Backend tính số dư và hạn mức từ kế hoạch cùng giao dịch đã xác nhận. LLM chỉ diễn giải
hoặc đề xuất dữ liệu cần kiểm tra. SQLCipher, nháp offline và bộ điều phối fallback
media chung là yêu cầu kiến trúc đích. Các ngưỡng F1, độ trễ và chất lượng trong
[đặc tả](docs/SPECIFICATION.md) là mục tiêu, không phải kết quả đã đo của toàn hệ thống.

## Cấu trúc repository

```text
Project1/
├── frontend/                  # Flutter và demo Streamlit
│   ├── lib/                   # app/, core/, features/, shared/
│   ├── test/                  # Unit/widget tests Flutter
│   ├── supabase/schema.sql    # Schema PostgreSQL, triggers, RLS và views
│   ├── app.py                 # Điểm khởi chạy Streamlit
│   └── demo_pipeline.py       # Điều phối fallback riêng cho demo
├── backend/
│   ├── app/                   # api/, application/, domain/, infrastructure/, workers/
│   ├── scripts/               # Chuẩn bị dữ liệu, tải/huấn luyện/export model
│   ├── tests/                 # Kiểm thử Python
│   ├── supabase/migrations/   # Migration bổ sung cho schema gốc
│   └── compose.yaml           # API, Redis và Celery worker
├── data/                      # Dữ liệu và các bộ đánh giá
├── weights/                   # Checkpoint, cache và model tải riêng
├── notebooks/                 # Thực nghiệm/huấn luyện
├── tests/                     # Dataset, browser và Java backend E2E
├── postman/                   # Collection và mẫu môi trường API
├── docs/                      # Đặc tả, ADR và hướng dẫn
├── GLOSSARY.md                 # Thuật ngữ miền dùng chung
└── deploy/vps/                # Docker Compose, Caddy và cấu hình mẫu trên VPS
```

## Phụ lục cho người phát triển backend riêng

Bỏ qua phần này khi chạy app của nhóm. Hướng dẫn dưới đây dành cho backend riêng
ở cổng 8000 với một dự án Supabase thử nghiệm tách biệt.

Các lệnh bên dưới dùng PowerShell. Bắt đầu tại thư mục gốc repository.

### 1. Môi trường

- Python **3.12 trở lên**, theo `backend/pyproject.toml`.
- Flutter có Dart tương thích **`^3.11.1`**, theo `frontend/pubspec.yaml`.
  CI hiện dùng Flutter **3.47.7**.
- Một project Supabase cho Auth và PostgreSQL.
- Docker Desktop/Compose nếu chạy Redis, worker hoặc backend bằng container.

### 2. Database và Auth

Trong SQL Editor của project Supabase mới, chạy
[`frontend/supabase/schema.sql`](frontend/supabase/schema.sql), sau đó lần lượt
chạy các migration trong [`backend/supabase/migrations/`](backend/supabase/migrations/):

1. `202610030001_transaction_reference_guard.sql`
2. `202610030002_management_guards.sql`
3. `202610060001_management_category_parent_guard.sql`
4. `202610180001_auth_profile_email_sync.sql`
5. `202610220001_wallet_initial_income.sql`
6. `202611010001_budget_plan_engine.sql`

Với database đã có dữ liệu, kiểm tra các migration đã áp dụng và chạy phần còn
thiếu. Khởi động FastAPI không tự áp dụng schema/migration.

Cấu hình SMTP, mẫu email OTP, URL chuyển hướng và Anonymous Sign-Ins theo
[`frontend/supabase/README.md`](frontend/supabase/README.md). Các thiết lập này
thực hiện trên Supabase; sửa `.env` không tự cập nhật dịch vụ Auth.

### 3. Backend FastAPI

Khối này dùng `uv` để tạo môi trường mới. Nếu đã cài Python 3.12 kèm
Python Launcher, có thể thay dòng `uv venv` bằng `py -3.12 -m venv .venv`.
Nếu chỉ cần chạy kiểm thử, chuyển đến [hướng dẫn A8](#kiểm-thử-a8-trên-windows)
để bỏ qua cấu hình Supabase riêng.

```powershell
cd backend
uv venv --python 3.12 --seed .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt -r requirements-classifier.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Chỉ khi phát triển backend trên máy, điền các biến theo
[`backend/.env.example`](backend/.env.example). Nếu đã có `.env`, chỉ bổ sung
biến còn thiếu và giữ khóa cá nhân đang hoạt động. Đoạn sau minh họa cấu hình
Supabase và Redis cho backend trên máy.

```dotenv
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_PUBLISHABLE_KEY=your-publishable-key
REDIS_URL=redis://localhost:6379/0
```

Backend và Flutter phải trỏ tới cùng project. Dùng publishable key hoặc legacy
anon key. Dữ liệu tài chính được truy cập theo JWT người dùng và RLS. Giữ khóa
cloud thật ngoài Git và Flutter. Cấu hình ở đây không cập nhật VPS.
Chỉ cấp `DATABASE_URL` trong [phiên quản trị riêng](backend/README.md#apply-the-migrations).

Từ thư mục `backend/`, chạy API:

```powershell
python -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Kiểm tra `http://localhost:8000/health` trả `{"status":"ok"}`;
Swagger ở `http://localhost:8000/docs`. Health thành công chỉ xác nhận API đang
chạy; các endpoint tài chính còn cần Supabase được cấu hình và JWT hợp lệ.

Có thể chạy cả API, Redis và worker bằng `docker compose up --build` từ
`backend/` bằng Docker Compose v2 của Docker Desktop. Sau khi cập nhật code, chạy lại
`docker compose up --build -d --wait`; nút Start/Restart trong Docker Desktop
chỉ dùng lại image cũ và có thể gây 404 ở các route mới dù `/health` vẫn OK.
Luồng CRUD tài chính và phân tích text hiện không cần worker để xử lý
request. Xem thêm [hướng dẫn backend](backend/README.md).

### 4. Flutter

Mở terminal thứ hai, từ thư mục gốc:

```powershell
cd frontend
flutter pub get
flutter run -d chrome --web-port=5173 --dart-define=API_BASE_URL=http://localhost:8000 --dart-define=SUPABASE_URL=https://your-project.supabase.co --dart-define=SUPABASE_ANON_KEY=your-publishable-key
```

`SUPABASE_ANON_KEY` là tên biến phía Flutter, có thể nhận publishable key của
project. Hai biến Supabase trên ghi đè giá trị mặc định trong
[`supabase_config.dart`](frontend/lib/core/config/supabase_config.dart).

Backend và Flutter **phải trỏ cùng một Supabase project**. Backend xác thực token
bằng `SUPABASE_URL` + `SUPABASE_PUBLISHABLE_KEY` trong `backend/.env`; token do
project khác ký sẽ bị từ chối với `401` và frontend hiện "Phiên đã hết hạn".

Với Android emulator, đổi URL API thành `http://10.0.2.2:8000` và chọn thiết bị
Android bằng `-d <device-id>`. Điện thoại thật dùng IP LAN của máy chạy backend.
`API_BASE_URL` là URL gốc, không thêm `/api/v1`. Khi đổi `--dart-define`, chạy lại
ứng dụng. Bản production dùng API HTTPS.

Backend mặc định cho phép web origin `http://localhost:5173` và
`http://127.0.0.1:5173`; cổng/origin khác cần cấu hình `CORS_ORIGINS` dưới dạng
mảng JSON trong `backend/.env` rồi khởi động lại backend.

## Chuẩn bị model và chạy demo AI

CRUD tài chính không cần tải mô hình. Để API và Streamlit phân loại bằng Model 1,
hãy đặt **toàn bộ thư mục adapter LoRA** tại `weights/checkpoints/classifier_lora/`.
Git không chứa adapter. Dùng kết quả huấn luyện đã lưu hoặc [huấn luyện trên Colab](docs/COLAB_SETUP.md).
Chạy từ thư mục gốc trong môi trường Python của backend.

```powershell
python -m pip install -r backend/requirements.txt -r backend/requirements-lora-inference.txt
python backend/scripts/prepare_lora_model.py
python backend/scripts/prepare_lora_model.py --local-files-only
```

Script tải đúng phiên bản PhoBERT nền mà adapter yêu cầu và kiểm tra suy luận
offline. Biến `CLASSIFIER_BACKEND` cũ được bỏ qua. Nếu thiếu mô hình, ứng dụng
vẫn có thể dùng dịch vụ dự phòng hoặc yêu cầu kiểm tra danh mục thủ công.
Xem [cấu hình đường dẫn và thiết bị](backend/app/infrastructure/ai/classifier/README.md).

Nếu máy build Android không truy cập được GitHub Releases, có thể chuẩn bị trước PhoWhisper trên máy có mạng bằng hai lệnh sau.

```powershell
python backend/scripts/download_asr_model.py
python frontend/scripts/prepare_voice_assets.py
```

Sau đó build/chạy lại Flutter. Xem [hướng dẫn Model 3](docs/MODEL3_SETUP.md)
cho kiểm tra SHA256, tải từ repository private và cài runtime Python ASR.

Demo Streamlit chạy độc lập, từ thư mục gốc trong môi trường Python đã chọn:

```powershell
python -m pip install -r frontend/requirements-demo.txt
python -m streamlit run frontend/app.py
```

Mở `http://localhost:8501`. Demo không cần khởi động FastAPI. Làm theo
[hướng dẫn Streamlit](frontend/STREAMLIT_DEMO.md) để chuẩn bị checkpoint/dữ liệu,
cấu hình Qwen/Gemini, xem giới hạn file và nhận biết chế độ MOCK.
Phiên bản model cloud chọn theo tác vụ và quyền truy cập của tài khoản; không
coi tên model trong cấu hình mẫu là bảo đảm dịch vụ đang khả dụng.

## Kiểm tra và tài liệu liên quan

### Kiểm thử A8 trên Windows

Dùng PowerShell từ gốc repository. Để mở ứng dụng Android trên VPS, chỉ cần
[làm theo hướng dẫn Android](#chạy-ứng-dụng-android-với-vps-và-supabase-cloud).
Các bước dưới đây dành cho kiểm thử tự động với dữ liệu riêng.

**1. Cài một lần.** Dùng [uv](https://docs.astral.sh/uv/) để chọn Python 3.12
ngay cả khi `python` trên máy là 3.11. Bỏ qua hai lệnh tạo môi trường nếu
đã tạo đúng phiên bản. Không cần kích hoạt môi trường hay đổi PATH.

```powershell
uv venv --python 3.12 --seed .venv-a8
.\.venv-a8\Scripts\python.exe -m pip install -r backend/requirements-dev.txt -r backend/requirements-classifier.txt
.\.venv-a8\Scripts\python.exe -m pip check
uv venv --python 3.12 --seed .venv-browser-a8
.\.venv-browser-a8\Scripts\python.exe -m pip install -r tests/browser/requirements.txt
```

Nếu đã có Python 3.12 và Python Launcher, có thể thay mỗi lệnh
`uv venv --python 3.12 --seed <thư-mục>` bằng `py -3.12 -m venv <thư-mục>`.
Nếu chỉ chạy pytest, bỏ các lệnh Selenium và hai dòng dùng `$webPy` ở bước 2.
Bộ pytest đầy đủ cần cả `requirements-dev.txt` và `requirements-classifier.txt`.

**2. Chuẩn bị mỗi lượt.** Trong cùng cửa sổ PowerShell, chạy khối sau từ
gốc repo. Cả hai dòng phiên bản phải hiện `Python 3.12.x`. Git cần có commit
A8. Mỗi lượt có thư mục `$demo` mới, không sao chép `backend/.env` hay báo cáo
của lượt trước. Giữ cửa sổ này để dùng các biến trong tab **Lệnh chạy**.

```powershell
$ErrorActionPreference = 'Stop'
$py = (Resolve-Path .\.venv-a8\Scripts\python.exe).Path
$webPy = (Resolve-Path .\.venv-browser-a8\Scripts\python.exe).Path
& $py --version
& $webPy --version
$sha = 'ca1352d25d4b78b5e7406381492289f3ba0851e8'
$p = 'a8-' + [guid]::NewGuid().ToString('N').Substring(0, 8)
$demo = Join-Path $env:TEMP $p
New-Item -ItemType Directory -Path $demo | Out-Null
git archive --format=zip --output="$demo/source.zip" $sha
if ($LASTEXITCODE) { throw 'Kiểm tra lại SHA A8 trong Git.' }
& $py -m zipfile -e "$demo/source.zip" $demo
if ($LASTEXITCODE) { throw 'Không giải nén được A8.' }
Set-Location -LiteralPath $demo
```

**3. Chạy Python.** Từ bước này, chỉ chạy tiếp khi lệnh trước thành công.
Hai lệnh ngắn chọn một phần của bộ pytest đầy đủ.

```powershell
Set-Location "$demo/backend"
& $py -m pytest tests/unit/test_current_plan.py -q
& $py -m pytest tests/api/test_transactions.py::test_pagination_limits tests/api/test_ai_lifecycle.py -q
```

Để lưu JUnit, JSON, HTML và kiểm tra **độ phủ nhánh lớn hơn 90%** như CI,
chạy khối sau. Đúng 90% vẫn trượt. Xem báo cáo trong `$demo/backend`.

```powershell
Set-Location "$demo/backend"
& $py -m coverage run --branch --source=app -m pytest tests -q --junitxml=backend.xml
if ($LASTEXITCODE) { throw 'pytest không đạt' }
& $py -m coverage json -o coverage.json
& $py -m coverage html
& $py ../tests/backend-e2e/docker/check_branch_coverage.py coverage.json
```

**4. Chạy Integration Test và k6.** Bật Docker Desktop ở chế độ Linux.
Dựng một bộ dịch vụ riêng cho cả hai lệnh. Tên project `$p` và tham số
`@dc` phải giữ nguyên trong cùng phiên. Các dịch vụ thử chạy trong Docker.

```powershell
Set-Location "$demo/tests/backend-e2e"
if (Test-Path .env.ci) { throw 'Đã có .env.ci. Dùng bản thử mới.' }
$env:E2E_LOCAL = 'true'
& $py docker/generate_env.py
if ($LASTEXITCODE) { throw 'Không tạo được cấu hình thử.' }
$dc = @('compose','--project-name',$p,'--env-file','.env.ci')
docker @dc build api tests
if ($LASTEXITCODE) { throw 'Kiểm tra Docker và log build.' }
docker @dc up --detach --wait --wait-timeout 240 api
if ($LASTEXITCODE) { throw 'API thử chưa sẵn sàng.' }
New-Item -ItemType Directory -Force ../performance/results | Out-Null
```

Để minh họa nhanh, chọn riêng `IngestionIT` bằng Maven Failsafe ở pha `verify`.

```powershell
Set-Location "$demo/tests/backend-e2e"
docker @dc run --rm --no-deps tests mvn -B "-Dit.test=IngestionIT" verify
```

Để chạy tất cả các ca tích hợp và lưu XML, dùng khối sau trong cùng thư mục.

```powershell
docker @dc run --name "$p-tests" --no-deps tests
docker cp "${p}-tests:/tests/target/failsafe-reports" "$demo/failsafe-reports"
```

Chỉ chạy [k6](tests/performance/README.md) khi API thử đã sẵn sàng. Xem
`$demo/tests/performance/results/summary.json`. Không hướng tải tới VPS.

```powershell
Set-Location "$demo/tests/backend-e2e"
docker @dc -f compose.yaml -f ../performance/compose.yaml run --rm --no-deps performance
```

Sau khi lưu kết quả, dọn duy nhất project vừa tạo trong cùng cửa sổ.
Không đưa `.env.ci` hoặc thư mục tạm chứa khóa thử vào hồ sơ chia sẻ.

```powershell
Set-Location "$demo/tests/backend-e2e"
docker @dc -f compose.yaml -f ../performance/compose.yaml down --volumes
if ($LASTEXITCODE -eq 0) { Remove-Item -LiteralPath .env.ci }
```

**5. Chạy Flutter và Selenium.** Dùng Flutter **3.47.7** theo CI và
Chrome. Chạy `flutter pub get` theo lockfile trước khi build web, kể cả
khi chỉ chạy Selenium. Lệnh cuối chạy 7 ca smoke. [TC15](tests/coursework/tv4/README.md#tc15-với-chrome)
dùng tài khoản và ví thử riêng.

```powershell
Set-Location "$demo/frontend"
flutter pub get --enforce-lockfile
flutter test --no-pub --coverage --reporter expanded
& $py scripts/check_line_coverage.py
Set-Location $demo
& $webPy tests/browser/build_web.py
if ($LASTEXITCODE) { throw 'Build web chưa đạt' }
& $webPy tests/browser/run.py --browser chrome
```

### Kiểm tra thường ngày

Với môi trường Python từ 3.12 đã kích hoạt và cài đủ hai nhóm phụ thuộc,
chạy các lệnh sau trong từng thư mục tương ứng.

```powershell
# Từ thư mục backend/
python -m pytest
python -m ruff check .

# Từ thư mục frontend/
flutter analyze
flutter test --coverage
python scripts/check_line_coverage.py
```

Flutter CI yêu cầu độ phủ **dòng** trong LCOV lớn hơn 90% trước khi build.
Tỷ lệ được so bằng số dòng thực thi trên số dòng ghi nhận, chưa làm tròn.
Đây là chỉ số riêng với độ phủ nhánh của backend. Tải báo cáo và log build
trong `flutter-checks-<run_id>-<attempt>`. APK debug chỉ được lưu trong
`flutter-debug-apk-<run_id>-<attempt>` sau khi xác minh PhoWhisper.
Cả hai artifact được giữ 7 ngày.

Kiểm thử sinh trắc học, thông báo và chia sẻ/lưu file còn cần kiểm tra trên thiết
bị thật. Hướng dẫn các bộ kiểm thử khác nằm tại
[Java backend E2E](tests/backend-e2e/README.md),
[browser/Selenium](tests/browser/README.md) và [Postman](postman/README.md).

- [Đặc tả hệ thống và kiến trúc đích](docs/SPECIFICATION.md)
- [Thuật ngữ dùng chung](GLOSSARY.md) và [quyết định kiến trúc](docs/adr/)
- [Hướng dẫn frontend](frontend/README.md) và [backend](backend/README.md)
- [Taxonomy và quy tắc gán nhãn](docs/DATA_TAXONOMY_AND_ANNOTATION.md)
- [Bàn giao dataset Model 1](docs/MODEL1_MERGED_DATASET.md)
- [Phát hành Android APK và backend trên VPS](docs/release-v1.md)
- [Lịch sử thay đổi](CHANGELOG.md)
- [GitHub Issues — yêu cầu và công việc triển khai](https://github.com/Drista4real/Project1/issues)
