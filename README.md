# Kakeibo Zen — Quản lý tài chính cá nhân

**Đề tài 17. Hệ thống Quản lý Tài chính Cá nhân Dự báo Dòng tiền Thông minh**

Kakeibo Zen giúp người dùng ghi thu chi, quản lý ví, lập ngân sách và theo dõi kế hoạch chi tiêu.
Người dùng có thể tạo bản nháp từ văn bản, giọng nói hoặc ảnh hóa đơn, rồi kiểm tra trước khi lưu.

## Mục lục

- [Lấy mã nguồn](#lấy-mã-nguồn)
- [Chạy ứng dụng Android](#chạy-ứng-dụng-android-với-vps-và-supabase-cloud)
- [Kiểm thử A8 trên Windows](#kiểm-thử-a8-trên-windows)
  - [Môi trường Python](#bước-1-cài-môi-trường-python) và [bản sao A8](#bước-2-chuẩn-bị-bản-sao-a8)
  - [Unit Test, API và độ phủ](#bước-3-kiểm-thử-python)
  - [Integration Test và k6](#bước-4-kiểm-thử-tích-hợp-và-k6), [dọn Docker](#dọn-docker)
  - [Flutter và Selenium](#bước-5-kiểm-thử-flutter-và-selenium)
- [CI/CD và báo lỗi](#cicd-và-báo-lỗi)
- [Kiến trúc và mã nguồn](#kiến-trúc-và-mã-nguồn)
- [Tài liệu chuyên sâu](#tài-liệu-chuyên-sâu)

## Lấy mã nguồn

Nếu đã clone, mở PowerShell tại thư mục gốc có `.git` và bỏ qua khối lệnh này.
Trên máy mới, cài Git và mở PowerShell. Nếu chỉ có bản **Download ZIP**, cũng cần clone để có lịch sử Git cho bước 2.

```powershell
git clone --branch develop --single-branch https://github.com/Drista4real/Project1.git Project1-A8
if ($LASTEXITCODE) { throw 'Kiểm tra kết nối Git và thư mục đích.' }
Set-Location .\Project1-A8
```

## Chạy ứng dụng Android với VPS và Supabase Cloud

Dùng Flutter 3.47.7, Android SDK, Internet và điện thoại hoặc máy ảo Android.
Ứng dụng mặc định kết nối VPS và Supabase Pro của nhóm. Có thể tắt Docker và bỏ qua cấu hình `backend/.env`.
**Thao tác lưu, sửa và xóa ảnh hưởng dữ liệu thật** của tài khoản đăng nhập. Dùng môi trường riêng ở phần A8 để kiểm thử.

Mở máy ảo hoặc kết nối điện thoại rồi chạy từ gốc dự án. Thay `emulator-5554` bằng ID từ `flutter devices`.

```powershell
flutter doctor
Push-Location frontend
flutter pub get
flutter devices
flutter run -d emulator-5554
Pop-Location
```

Trong VS Code, cài extension Flutter rồi chọn **Kakeibo - VPS**. Máy ảo mặc định là `Kakeibo_API_35`.
Nếu dùng máy ảo khác, lấy ID từ `flutter emulators` và sửa `dart.env.KAKEIBO_AVD` trong [settings.json](.vscode/settings.json).
Lần build đầu có thể tải khoảng 104 MB [PhoWhisper](docs/MODEL3_SETUP.md).

Khi API chậm, kiểm tra [trạng thái VPS](https://kakeibozen.duckdns.org/health).
Mã 503 ở [trạng thái Model 1](https://kakeibozen.duckdns.org/ready/ai) chỉ phản ánh tình trạng mô hình phân loại.

## Kiểm thử A8 trên Windows

Phiên bản đã chốt là [`ca1352d`](https://github.com/Drista4real/Project1/commit/ca1352d25d4b78b5e7406381492289f3ba0851e8) trên `develop`.
Dùng **cùng một cửa sổ PowerShell** từ gốc dự án. Máy mới bắt đầu ở bước 1. Máy đã cài đủ gói bắt đầu ở bước 2.
Chỉ chạy tiếp khi lệnh trước thành công. Các ô dưới đây thuộc tab **Lệnh chạy** trong bảng phân công.

| Muốn chạy | Cần chuẩn bị | Lệnh trong bảng |
|---|---|---|
| Unit Test, độ phủ và API Python | Python 3.12, bước 1–2 | E8, E9, E11 |
| Java Integration và k6 | Bước 1–2 và Docker Desktop ở bước 4 | E10, E14 |
| Flutter và Selenium | Bước 1–2, Flutter 3.47.7 và Chrome | E12 rồi E13 |

### Bước 1. Cài môi trường Python

Dùng [uv](https://docs.astral.sh/uv/). Nếu đã có Python 3.12 và Python Launcher, có thể thay `uv venv --python 3.12 --seed` bằng `py -3.12 -m venv`.
Chỉ tạo môi trường mới khi thư mục tương ứng chưa tồn tại. Bộ pytest đầy đủ cần cả gói dev và classifier.

```powershell
if (!(Test-Path .venv-a8)) { uv venv --python 3.12 --seed .venv-a8 }
.\.venv-a8\Scripts\python.exe -m pip install -r backend/requirements-dev.txt -r backend/requirements-classifier.txt
.\.venv-a8\Scripts\python.exe -m pip check
if (!(Test-Path .venv-browser-a8)) { uv venv --python 3.12 --seed .venv-browser-a8 }
.\.venv-browser-a8\Scripts\python.exe -m pip install -r tests/browser/requirements.txt
```

### Bước 2. Chuẩn bị bản sao A8

Kiểm tra hai dòng phiên bản đều là `Python 3.12.x` và SHA bắt đầu bằng `ca1352d`.
Mỗi lượt tạo một thư mục mới trong `$env:TEMP`. Mã và kết quả thử nằm trong `$demo`, tách khỏi báo cáo trước đó.

```powershell
$ErrorActionPreference = 'Stop'
if (!(Test-Path .git)) { throw 'Mở thư mục gốc của bản git clone.' }
$py = (Resolve-Path .\.venv-a8\Scripts\python.exe).Path
$webPy = (Resolve-Path .\.venv-browser-a8\Scripts\python.exe).Path
& $py --version
& $webPy --version
$sha = 'ca1352d25d4b78b5e7406381492289f3ba0851e8'
git rev-parse --verify --quiet "$sha^{commit}"
if ($LASTEXITCODE) { throw 'Thiếu commit A8. Hãy lấy đầy đủ lịch sử develop.' }
$p = 'a8-' + [guid]::NewGuid().ToString('N').Substring(0, 8)
$demo = Join-Path $env:TEMP $p
New-Item -ItemType Directory -Path $demo | Out-Null
git archive --format=zip --output="$demo/source.zip" $sha
if ($LASTEXITCODE) { throw 'Không xuất được mã A8 từ Git.' }
& $py -m zipfile -e "$demo/source.zip" $demo
if ($LASTEXITCODE) { throw 'Không giải nén được A8.' }
Set-Location -LiteralPath $demo
```

Nếu bản clone thiếu commit, chạy `git fetch origin develop` từ gốc dự án rồi lặp lại bước 2.
Với bản clone giới hạn lịch sử, thay lệnh fetch bằng `git fetch --unshallow origin develop`.

### Bước 3. Kiểm thử Python

Chọn một hoặc cả hai nhóm ca dưới đây. Nhóm API chạy trong tiến trình Python.
Để kiểm thử HTTP với PostgreSQL trong Docker, xem bước 4 hoặc [bộ Postman](postman/README.md).

```powershell
# E8. Unit Test cho cách chọn kế hoạch theo ngày và hạn sử dụng
Set-Location "$demo/backend"
& $py -m pytest tests/unit/test_current_plan.py -q

# E11. API phân trang và vòng đời dịch vụ AI
Set-Location "$demo/backend"
& $py -m pytest tests/api/test_transactions.py::test_pagination_limits tests/api/test_ai_lifecycle.py -q
```

**Toàn bộ pytest và độ phủ.** Hai nhóm trên đã nằm trong bộ này. CI yêu cầu độ phủ nhánh **lớn hơn 90%**.
Xem `backend.xml`, `coverage.json` và `htmlcov/index.html` trong `$demo/backend`.

```powershell
Set-Location "$demo/backend"
& $py -m coverage run --branch --source=app -m pytest tests -q --junitxml=backend.xml
if ($LASTEXITCODE) { throw 'pytest không đạt' }
& $py -m coverage json -o coverage.json
& $py -m coverage html
& $py ../tests/backend-e2e/docker/check_branch_coverage.py coverage.json
```

### Bước 4. Kiểm thử tích hợp và k6

Bật Docker Desktop ở chế độ Linux. Java 21 và Maven chạy trong container.
Compose dựng PostgreSQL, Auth, PostgREST và FastAPI riêng. Giữ nguyên `$p` và `@dc` cho đến khi dọn xong.

```powershell
Set-Location "$demo/tests/backend-e2e"
$engine = docker info --format '{{.OSType}}'
if ($LASTEXITCODE -or $engine -ne 'linux') { throw 'Bật Docker Desktop ở chế độ Linux rồi thử lại.' }
if (Test-Path .env.ci) { throw 'Đã có .env.ci. Dùng bản thử mới.' }
$env:E2E_LOCAL = 'true'
& $py docker/generate_env.py
if ($LASTEXITCODE) { throw 'Không tạo được cấu hình thử.' }
$dc = @('compose','--project-name',$p,'--env-file','.env.ci')
docker @dc build api tests
if ($LASTEXITCODE) { throw 'Kiểm tra log build trước khi dựng lại.' }
docker @dc up --detach --wait --wait-timeout 240 api
if ($LASTEXITCODE) { throw 'API thử chưa sẵn sàng.' }
New-Item -ItemType Directory -Force ../performance/results | Out-Null
```

**Chạy nhanh.** Chọn riêng lớp `IngestionIT` ở pha `verify` của Maven Failsafe.

```powershell
Set-Location "$demo/tests/backend-e2e"
docker @dc run --rm --no-deps tests mvn -B "-Dit.test=IngestionIT" verify
```

**Chạy toàn bộ, gồm cả `IngestionIT`.** Docker tự xóa container Maven sau khi chạy. XML nằm ở `$demo/java/failsafe-reports`.

```powershell
Set-Location "$demo/tests/backend-e2e"
New-Item -ItemType Directory -Force "$demo/java" | Out-Null
docker @dc run --rm --no-deps --volume "${demo}/java:/tests/target" tests
if ($LASTEXITCODE) { throw 'Kiểm tra log Maven và XML Failsafe.' }
```

**Kiểm thử tải.** Chạy [k6](tests/performance/README.md) với 5 người dùng ảo trong 30 giây trên cùng mạng Docker.
Xem `$demo/tests/performance/results/summary.json`. Không chạy tải lên VPS hoặc Supabase chung.

```powershell
Set-Location "$demo/tests/backend-e2e"
docker @dc -f compose.yaml -f ../performance/compose.yaml run --rm --no-deps performance
```

#### Dọn Docker

Sau khi lưu báo cáo, dọn dịch vụ và volume của lượt thử. Không chia sẻ `.env.ci` hoặc log chứa thông tin phiên.

```powershell
Set-Location "$demo/tests/backend-e2e"
if (!$dc -or $p -notmatch '^a8-[0-9a-f]{8}$' -or $demo -ne (Join-Path $env:TEMP $p)) { throw 'Kiểm tra lại phiên A8.' }
docker @dc -f compose.yaml -f ../performance/compose.yaml down --volumes
if ($LASTEXITCODE) { throw 'Giữ .env.ci để kiểm tra lỗi Docker.' }
Remove-Item -LiteralPath .env.ci
Remove-Item -LiteralPath Env:E2E_LOCAL
```

### Bước 5. Kiểm thử Flutter và Selenium

**Flutter.** CI yêu cầu độ phủ dòng trong `$demo/frontend/coverage/lcov.info` **lớn hơn 90%**.

```powershell
Set-Location "$demo/frontend"
flutter pub get --enforce-lockfile
flutter test --no-pub --coverage --reporter expanded
& $py scripts/check_line_coverage.py
```

**Selenium.** Chạy 7 ca smoke trên Chrome. Nếu bỏ qua bộ Flutter, vẫn cần chạy
`flutter pub get --enforce-lockfile` trong `$demo/frontend` trước khi build web.

```powershell
Set-Location $demo
& $webPy tests/browser/build_web.py
if ($LASTEXITCODE) { throw 'Build web chưa đạt' }
& $webPy tests/browser/run.py --browser chrome
```

Xem kết quả trong `$demo/tests/browser/artifacts/chrome`. [TC15](tests/coursework/tv4/README.md#tc15-với-chrome)
kiểm tra số dư với hai ví và hai tài khoản thử riêng. Xem thêm [hướng dẫn Edge và Firefox](tests/browser/README.md).

## CI/CD và báo lỗi

- [GitHub Actions](https://github.com/Drista4real/Project1/actions) chọn bộ kiểm thử theo tệp thay đổi. [CI gate](.github/workflows/ci-gate.yml) kiểm tra các kết quả bắt buộc trên pull request.
- Nhóm triển khai thủ công theo [hướng dẫn VPS và khôi phục phiên bản](deploy/vps/README.md).
- Khi [báo lỗi](https://github.com/Drista4real/Project1/issues/new?template=bug_report.yml), ghi mã ca, SHA, môi trường, bước tái hiện, kết quả mong đợi và thực tế. Đính kèm bằng chứng đã lọc thông tin riêng tư. Khi kiểm lại, ghi phiên bản và kết quả mới vào cùng issue.

## Kiến trúc và mã nguồn

Flutter đăng nhập qua Supabase Auth rồi gửi token đến FastAPI. Backend truy cập PostgreSQL qua PostgREST theo quyền của người dùng (RLS).

| Mô hình | Vai trò |
|---|---|
| Model 1 | PhoBERT và LoRA phân loại giao dịch tiếng Việt. |
| Model 3 | PhoWhisper phiên âm trên Android. Phân loại và lưu giao dịch vẫn cần mạng. |
| Model 4 | Qwen đọc tổng tiền và ngày trên ảnh hóa đơn. |

| Thư mục | Nội dung |
|---|---|
| [frontend](frontend/) | Ứng dụng Flutter, kiểm thử widget, schema Supabase và demo Streamlit |
| [backend](backend/) | FastAPI, kiểm thử Python, migration và bộ xử lý AI |
| [tests](tests/) | Java E2E, Selenium, k6, dữ liệu kiểm thử và bài tập nhóm |
| [postman](postman/) | Collection và môi trường mẫu cho API |
| [docs](docs/) | Đặc tả, quyết định kiến trúc và hướng dẫn kỹ thuật |
| [deploy/vps](deploy/vps/) | Cấu hình triển khai, vận hành và khôi phục VPS |

## Tài liệu chuyên sâu

- **Cơ sở dữ liệu riêng.** Với dự án Supabase mới, áp dụng [schema gốc](frontend/supabase/schema.sql) rồi **tất cả** [migration SQL](backend/supabase/migrations/) theo thứ tự tên tệp tăng dần (25 tệp ở A8). Với cơ sở dữ liệu đã dùng, [kiểm tra các migration đã áp dụng](backend/README.md#apply-the-migrations). [Docker ở bước 4 tự chạy các tệp này](tests/backend-e2e/docker/migrate.sh).
- **Phát triển ứng dụng.** [Backend](backend/README.md), [Flutter](frontend/README.md), [Supabase Auth](frontend/supabase/README.md) và [demo Docker riêng](LOCAL_SETUP.md).
- **Kiểm thử.** [Đo độ phủ Python](backend/README.md#checks), [Java E2E](tests/backend-e2e/README.md) và [Selenium](tests/browser/README.md).
- **AI.** [Huấn luyện trên Colab](docs/COLAB_SETUP.md), [cấu hình phân loại](backend/app/infrastructure/ai/classifier/README.md) và [demo Streamlit](frontend/STREAMLIT_DEMO.md).
- **Thiết kế.** [Đặc tả](docs/SPECIFICATION.md), [thuật ngữ](GLOSSARY.md), [quyết định kiến trúc](docs/adr/) và [lịch sử thay đổi](CHANGELOG.md).
