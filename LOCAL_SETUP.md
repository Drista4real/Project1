# Kakeibo Zen • Kiểm thử riêng với Docker

**Để chạy app hằng ngày, dùng [Kakeibo - Render](README.md).** Chỉ thực hiện
các bước dưới đây khi cần dữ liệu mẫu cách ly. Nút Run của Dart và cấu hình
VS Code mặc định vẫn kết nối dịch vụ chung, kể cả khi Docker đang chạy.

**Đích đầu tiên** — Mở app trên Android, đăng nhập vào Supabase Local và nhìn thấy số dư mẫu **38.795.000 ₫** trong **Sổ thu chi**. Chỉ cần gói mã nguồn cho bước này. Không cần Render, tài khoản Supabase của nhóm, khóa AI hay GPU.

Hướng dẫn chính dành cho **Windows x64, PowerShell, Docker Desktop chạy Linux containers**. Chạy lệnh từ thư mục chứa `start-local.ps1`. Lần đầu cần Internet để tải thư viện, image Docker và công cụ Android. Nếu chưa có máy ảo, có thể chạy thử bằng Chrome ở mục 4.

**Đã cài đủ công cụ?** Mở PowerShell ở thư mục gốc, chạy `.\start-local.ps1 -Light` rồi đăng nhập bằng thông tin trong `dev/local/runtime/login.json`. Nếu mới cài, làm lần lượt mục 1–3. Chỉ đọc mục 5 khi cần AI.

## Nếu nhờ AI cài giúp

Đưa cho AI thư mục mã nguồn đã giải nén và dán đoạn sau. Nếu chỉ có tài liệu, AI cần lấy mã nguồn theo mục 1 trước.

> Đọc LOCAL_SETUP.md trong thư mục gốc. Kiểm tra hệ điều hành và những gì đã cài. Mục tiêu là chạy Kakeibo Zen bằng Docker và Supabase Local trên máy này. Ưu tiên bản Android -Light cho lần đầu. Nếu đã có demo đang chạy, kiểm tra trước khi thay đổi chế độ. Nếu thiếu Android, dùng Chrome để xác minh backend và nói rõ phần còn thiếu. Dùng đúng tên AVD và đường dẫn SDK của máy. Chạy từng bước, dừng chuỗi lệnh khi có lỗi và kiểm tra theo mục 7. Không dùng Supabase Cloud, không chạy reset, xóa volume, ghi đè .env hoặc sửa dữ liệu hiện có. Không in khóa, token hay mật khẩu. Để người dùng tự nhập thông tin đăng nhập trên máy. Chỉ bật cloud hoặc chạy thử tốn phí khi được yêu cầu. Báo lệnh đã chạy, HTTP status, số giao dịch, kết quả trên màn hình và phần nào chưa kiểm tra.

## 1. Lấy mã nguồn

**Cách A — Nhận file từ bạn trong nhóm.** Giải nén `Kakeibo-local.zip` vào thư mục ngắn, ví dụ `C:\dev`. Mở thư mục `Kakeibo-local` trong File Explorer, chọn **Open in Terminal** và dùng PowerShell. Đừng chạy lệnh ngay trong cửa sổ xem ZIP. Gói này không cần quyền đọc GitHub. Nếu có `Kakeibo-LoRA.zip`, để riêng tới mục 5.

Gói ZIP dành cho chạy demo, đã bỏ cấu hình Supabase Cloud mặc định trong Flutter và dữ liệu huấn luyện. Dùng script bên dưới để nạp cấu hình local của chính máy bạn.

**Cách B — Lấy từ GitHub.** Cần quyền đọc [Drista4real/Project1](https://github.com/Drista4real/Project1). Nếu đã có repo, cập nhật nhánh chứa thay đổi. Nếu tải mới, dùng nhánh `develop`.

```powershell
git clone --branch develop https://github.com/Drista4real/Project1.git Kakeibo-local
Set-Location Kakeibo-local
```

Kiểm tra thư mục hiện tại. Cả hai dòng phải trả `True` để dùng lệnh một bước.

```powershell
Test-Path .\dev\local\demo.py
Test-Path .\start-local.ps1
```

Nếu dòng hai là `False`, bản Git đang dùng có thể chưa có bước 2.6. Dùng gói ZIP hoặc chạy thủ công theo mục 4. Nếu dòng đầu cũng là `False`, kiểm tra lại thư mục gốc và nhánh.

## 2. Chuẩn bị máy một lần

| Cần gì | Cài đặt và dấu hiệu đúng |
| --- | --- |
| Git và Python | Cài [Git for Windows](https://git-scm.com/downloads/win) cho Flutter và [Python](https://www.python.org/downloads/windows/) 3.11 hoặc 3.12 cho script demo. Bật PATH. Backend có Python riêng bên trong Docker. |
| Docker Desktop | [Cài Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/), hoàn tất thiết lập WSL 2 nếu được yêu cầu, bật ảo hóa và mở Docker Desktop. Chờ engine sẵn sàng. |
| Flutter SDK | Dùng [Flutter stable](https://docs.flutter.dev/install/archive). Bản đã kiểm tra là 3.47.7, Dart 3.13.5. Thêm thư mục `bin` của Flutter vào PATH. Dự án cần Dart từ 3.11.1 đến dưới 4. |
| Android | Theo [hướng dẫn Flutter cho Android](https://docs.flutter.dev/platform-integration/android/setup). Cài Android Studio, SDK Platform, Build-Tools, Command-line Tools, Platform-Tools, Emulator và JDK tương thích. CI dùng Java 17. |
| Máy ảo | Mở [Device Manager](https://developer.android.com/studio/run/managing-avds) trong Android Studio → Create Virtual Device → chọn điện thoại → Android 15 (API 35, x86_64) → đặt tên `Kakeibo_API_35`. Có thể dùng AVD khác sẵn có. |

Mở PowerShell mới sau khi chỉnh PATH. Kiểm tra từng lệnh. Nếu chỉ dùng Chrome, bỏ qua phần máy ảo và Android SDK, vẫn tải thư viện Flutter ở cuối mục này rồi sang mục 4.

```powershell
git --version
python --version
docker version
docker compose version
flutter --version
flutter doctor -v
flutter emulators
```

- `docker version` phải có cả Client và Server. Không dùng Docker context của máy chủ từ xa.
- Xử lý lỗi ở mục **Android toolchain** của `flutter doctor`. Nếu thiếu giấy phép, chạy `flutter doctor --android-licenses` và tự đọc, chấp nhận điều khoản phù hợp. Không cần Visual Studio để chạy Android.
- Nếu chưa có `adb` trên PATH hoặc chưa có `frontend/android/local.properties`, đặt `ANDROID_HOME` theo **Android SDK Location** trong SDK Manager. Ví dụ dưới đây dùng vị trí phổ biến. Thay bằng vị trí thật nếu khác. Biến chỉ áp dụng trong cửa sổ PowerShell này.

```powershell
$env:ANDROID_HOME = Join-Path $env:LOCALAPPDATA 'Android\Sdk'
Test-Path "$env:ANDROID_HOME\platform-tools\adb.exe"
```

Dòng cuối phải trả `True`. Tải thư viện Flutter theo tệp khóa của dự án. Chạy xong phải trở lại thư mục gốc.

```powershell
Push-Location .\frontend
try {
    flutter pub get --enforce-lockfile
    if ($LASTEXITCODE -ne 0) { throw 'flutter pub get failed' }
} finally { Pop-Location }
```

## 3. Lần đầu chạy Android

Dùng PowerShell cho demo này. Để dùng Hot Reload với dữ liệu mẫu, xem mục 4.

Chạy **một** trong hai lệnh dưới. Nếu tên AVD đã đúng `Kakeibo_API_35`, chỉ cần lệnh đầu.

```powershell
.\start-local.ps1 -Light
```

Nếu dùng máy ảo khác, thay `Pixel_API_35` bằng **ID** trong `flutter emulators`:

```powershell
.\start-local.ps1 -Light -Avd Pixel_API_35
```

Script kiểm tra Docker, tạo Auth và database local, áp dụng migration, tạo tài khoản và dữ liệu giả, đợi máy ảo, kiểm tra kết nối rồi build và mở app. Terminal trả về sau khi mở Flutter. Không cần chạy SQL, Redis, Supabase CLI hoặc FastAPI riêng.

**Đăng nhập.** Mở `dev/local/runtime/login.json` bằng trình soạn thảo trên máy. Nhập `email` và `password` trong tệp vào app. Đừng chọn khách hoặc đăng ký mới nếu muốn thấy dữ liệu mẫu. Không gửi tệp này cho người khác. Nếu xuất hiện kế hoạch tháng, đóng bằng **X** để giữ số dư mẫu. Mở **Sổ thu chi**.

**Kiểm tra.** Trong PowerShell tại thư mục gốc:

```powershell
Invoke-RestMethod http://127.0.0.1:18000/health
Invoke-RestMethod http://127.0.0.1:18001/auth/v1/health
python -X utf8 dev/local/demo.py verify
```

| Kiểm tra | Kết quả mong đợi |
| --- | --- |
| FastAPI và Auth | `status = ok` và `name = GoTrue` |
| Database mới | 12 giao dịch, 5 thẻ, 11 liên kết thẻ, 3 giao dịch gắn thẻ Du lịch |
| Sổ thu chi trong tháng tạo dữ liệu | Số dư 38.795.000 ₫, thu 40.000.000 ₫, chi 3.205.000 ₫ |
| Ngân sách | Hạn mức 15.000.000 ₫, còn 11.795.000 ₫ |
| `/ready/ai` ở chế độ `-Light` | HTTP 503 là bình thường vì chưa nạp Model 1 |

Số dư gồm 2.000.000 ₫ có sẵn. Sau khi đổi tháng hoặc sửa dữ liệu, đối chiếu với `verify` thay vì ép số liệu về mẫu. Nếu chỉ cần thử giao dịch thủ công, **có thể dừng ở đây**.

## 4. Chạy thủ công hoặc dùng Chrome

Mở Docker Desktop. Dùng phương án này nếu chưa có script gốc, chưa có model hoặc muốn hot reload. Các tệp `flutter-*.json` được sinh tự động.

```powershell
python -X utf8 dev/local/demo.py start
.\dev\local\run-app.ps1 -Device chrome
```

Chrome cần cài trên máy. Web dùng `http://localhost:5173`. Giữ terminal mở khi chạy theo cách này. Để chạy Android thủ công thay cho Chrome, sau lệnh `demo.py start`:

```powershell
flutter emulators --launch Kakeibo_API_35
flutter devices
.\dev\local\check-android.ps1 -Device emulator-5554
.\dev\local\run-app.ps1 -Device emulator-5554
```

Bỏ qua lệnh mở AVD nếu đã chạy. Thay `emulator-5554` bằng **ID thiết bị đang chạy** của `flutter devices`. Khác với tên AVD dùng cho `-Avd`. Trên máy ảo, `10.0.2.2` trỏ đến máy tính. API dùng cổng 18000 và Supabase dùng 18001. Không dùng cấu hình này cho điện thoại thật.

## 5. Bật AI khi cần

| Lệnh từ thư mục gốc | Chức năng | Cần chuẩn bị |
| --- | --- | --- |
| `.\start-local.ps1 -Light` | Giao dịch thủ công, ví, ngân sách | Không cần model hoặc khóa |
| `.\start-local.ps1` | Thêm PhoBERT + LoRA chạy CPU | Mục 5A |
| `.\start-local.ps1 -Light -Cloud` | Qwen và Gemini, không nạp PhoBERT | Mục 5B |
| `.\start-local.ps1 -Cloud` | PhoBERT, Qwen và Gemini | Mục 5A và 5B |

### 5A. Phân loại tiếng Việt bằng PhoBERT + LoRA

Git không chứa adapter đã huấn luyện. Nếu được nhóm cấp `Kakeibo-LoRA.zip`, đặt tệp **bên cạnh** thư mục mã nguồn và chạy từ thư mục gốc. Nếu đã có adapter riêng, giữ nguyên và kiểm tra đường dẫn trước khi thay.

```powershell
Expand-Archive -LiteralPath ..\Kakeibo-LoRA.zip -DestinationPath .
Test-Path .\weights\checkpoints\classifier_lora\adapter_model.safetensors
Test-Path .\weights\checkpoints\classifier_lora\lora_config.json
```

Cả hai phải là `True`. Giữ cả tệp cấu hình và tokenizer đi cùng adapter. Nếu chưa có gói, xin nhóm cấp thư mục `classifier_lora` từ lần huấn luyện tin cậy. Không có adapter thì tiếp tục dùng `-Light`. Script dưới chỉ tải PhoBERT nền đúng phiên bản ghi trong `lora_config.json`.

**Chuẩn bị một lần bằng Docker.** Dùng image CPU của dự án để không cần cài PyTorch trên Windows. Cần kết nối tới Hugging Face khi cache còn trống. Chạy cả khối sau trong cùng một cửa sổ PowerShell:

```powershell
docker build --target local-ai -t kakeibo-model1 .\backend
if ($LASTEXITCODE -ne 0) { throw 'Model image build failed' }
$scripts = (Resolve-Path .\backend\scripts).Path
$adapter = (Resolve-Path .\weights\checkpoints\classifier_lora).Path
$cache = (New-Item -ItemType Directory -Force .\weights\cache\phobert-lora).FullName
docker run --rm --env PYTHONPATH=/app `
    --mount "type=bind,source=$scripts,target=/backend/scripts,readonly" `
    --mount "type=bind,source=$adapter,target=/weights/checkpoints/classifier_lora,readonly" `
    --mount "type=bind,source=$cache,target=/weights/cache/phobert-lora" `
    kakeibo-model1 python /backend/scripts/prepare_lora_model.py --device cpu
```

Đợi `"offline_verified": true` và kết quả phân loại `Ăn uống`. Sau đó:

```powershell
.\start-local.ps1
python -X utf8 dev/local/demo.py verify --ai
```

Cần thấy `Model 1 ready | LOCAL | Ăn uống | 40000 VND`. Nếu chép cache từ máy khác, phải giữ đủ `weights/cache/phobert-lora/`, gồm liên kết từ `snapshots` tới `blobs`. Nếu bị mất liên kết, chuẩn bị lại cache trên chính máy nhận.

### 5B. Qwen trên FPT Cloud và Gemini

Đây là tùy chọn có thể phát sinh phí và gửi dữ liệu ra ngoài. Chỉ dùng dữ liệu giả khi demo. Mỗi người tự dùng khóa được cấp phép. Không xin mật khẩu Supabase của nhóm hay sao chép nguyên `.env` từ máy khác.

```powershell
python -m pip install python-dotenv
if (-not (Test-Path .\backend\.env)) { New-Item -ItemType File .\backend\.env | Out-Null }
notepad .\backend\.env
```

Thêm hoặc cập nhật các dòng dưới trong trình soạn thảo. Không tạo biến trùng. Điền khóa sau dấu bằng từ [FPT Cloud Marketplace](https://marketplace.fptcloud.com/en/models/qwen2.5-vl-7b-instruct) và [Google AI Studio](https://aistudio.google.com/apikey). Không gửi khóa vào cuộc trò chuyện với AI. Tên model có thể thay đổi theo quyền của tài khoản. Để trống các trường Gemini tùy chọn sẽ dùng mặc định của backend cho chat và phân loại, đồng thời tắt model chat dự phòng.

```dotenv
FPT_API_KEY=
QWEN_BASE_URL=https://mkp-api.fptcloud.com/v1
QWEN_MODEL=Qwen2.5-VL-7B-Instruct
GEMINI_API_KEY=
GEMINI_MODEL=
GEMINI_INPUT_MODEL=
GEMINI_FALLBACK_MODEL=
```

Lưu tệp rồi chạy lệnh phù hợp ở bảng mục 5. Với đầy đủ model, chạy `python -X utf8 dev/local/demo.py verify --ai --cloud`. Nếu chỉ bật cloud trên bản nhẹ, dùng `python -X utf8 dev/local/demo.py verify --cloud`. Lệnh kiểm tra khởi tạo bộ kết nối, không xác nhận hạn mức hoặc gọi suy luận thật. Xem [bài thử có tính phí](dev/local/README.md#kiểm-thử-thật-qua-api-và-supabase-local) khi chủ tài khoản đồng ý.

### 5C. Nhập giọng nói trên Android

Tùy chọn riêng. File ONNX không nằm trong Git. Tải và chuẩn bị **trước** khi chạy lại lệnh mở app.

```powershell
python backend/scripts/download_asr_model.py
python frontend/scripts/prepare_voice_assets.py
```

Nếu bản phát hành yêu cầu quyền truy cập, xem [thiết lập Model 3](docs/MODEL3_SETUP.md). Cho phép micro trên Android khi thử. Có thể bỏ qua bước này nếu chỉ nhập bằng chữ.

## 6. Dừng và mở lại

- Dừng backend và giữ dữ liệu bằng `python -X utf8 dev/local/demo.py stop`. Đóng máy ảo riêng. Lần sau chạy lại lệnh đã chọn ở mục 5.
- Có thể đổi chế độ mà vẫn giữ dữ liệu. Dùng cùng một thư mục dự án. Hai bản sao trên cùng máy dùng chung tên Docker project `project1-local-demo` và cùng cổng, nhưng có thể sinh thông tin đăng nhập khác nhau.
- Không xóa `dev/local/runtime/`, volume Docker hay dùng `reset` để khắc phục lỗi thông thường. Không gửi thư mục runtime, `.env`, bản dump database hoặc đầu ra đầy đủ của `docker inspect` và `docker compose config`.

## 7. Nếu chưa chạy được

| Dấu hiệu | Việc cần kiểm tra |
| --- | --- |
| Không tìm thấy lệnh hoặc script | Mở PowerShell mới sau khi chỉnh PATH. Kiểm tra `Get-Location`, `Get-Command python,flutter,docker` và hai tệp ở mục 1. |
| PowerShell chặn script tải về | Kiểm tra nguồn ZIP và nội dung script. Nếu tin cậy, mở Properties của ZIP, chọn Unblock nếu có, giải nén lại vào thư mục mới. Không tắt chính sách bảo mật toàn máy. |
| Docker báo không kết nối được engine | Mở Docker Desktop, kiểm tra Linux containers và `docker version`. Nếu CLI thiếu `docker desktop start`, mở Desktop thủ công trước khi chạy lại. |
| Cổng bị chiếm | Xem `docker ps` và `Get-NetTCPConnection -LocalPort 18000,18001,18025,5173 -ErrorAction SilentlyContinue`. Chỉ dừng đúng phiên demo do bạn quản lý. |
| Máy ảo không được tìm thấy | Kiểm tra đường dẫn SDK và `flutter emulators`. Mở AVD trong Device Manager, chờ màn hình chính, chạy `flutter devices` rồi dùng đúng tên sau `-Avd`. |
| Flutter báo thiếu symlink hoặc lỗi Gradle | Nếu được Flutter yêu cầu, bật Developer Mode của Windows. Kiểm tra Android toolchain, SDK, JDK và mạng. Nếu Maven trả 429, đợi rồi thử lại. |
| App trắng, 401 hoặc sai dữ liệu | Kiểm tra `python -X utf8 dev/local/demo.py verify`. Dừng app cũ, mở lại bằng script để nạp đúng cổng và đăng nhập đúng tài khoản demo. Tránh chạy `flutter run` trần hoặc dùng cổng 8000 của cấu hình khác. |
| API hoạt động, Model 1 trả 503 | Bình thường ở bản nhẹ. Nếu cần AI, kiểm tra mục 5A và chạy lại với chế độ phù hợp. |
| Lỗi migration, mật khẩu database hoặc quyền truy cập | Kiểm tra có dùng đúng thư mục đã khởi tạo không. Dừng thao tác ghi, giữ dữ liệu và báo lỗi đã che thông tin nhạy cảm cho nhóm. |

Nếu cần nhờ trợ giúp, gửi tên bước lỗi, lệnh đã chạy, phiên bản Flutter, mã HTTP, vài dòng lỗi đã che thông tin riêng và cho biết đang dùng ZIP hay Git. Xem [hướng dẫn chi tiết và bài thử Android](dev/local/README.md).
