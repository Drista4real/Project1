# Phát hành v1: Android APK + Render Docker

## 1. Backend trên Render

Nhóm dùng [Project1](https://dashboard.render.com/web/srv-dceb9fk9v7es73afg9b0)
từ nhánh `develop` của `Drista4real/Project1`. Flutter mặc định gọi
`https://project1-lpw3.onrender.com`. Chạy app không yêu cầu tạo service
hoặc deploy. Không commit `backend/.env`, keystore hoặc `key.properties`.

Trước khi phát hành, kiểm tra **Settings**, **Environment** và commit
**Live** trên Dashboard. Khi đối chiếu ngày 13/12/2026, dịch vụ `Project1`
dùng **Auto-Deploy → On Commit**. [Blueprint](../render.yaml) khai báo tên
`kakeibo-api` và tắt tự triển khai. Không đồng bộ mẫu này vào dịch vụ đang
chạy nếu chưa xác nhận liên kết Blueprint. Giữ khóa riêng trên Render.

### Lưu cấu hình trước khi triển khai

Trong **Environment**, chọn **Save only** để chuẩn bị biến cho lần deploy
tiếp theo. Bản Live tiếp tục dùng cấu hình cũ. Đối chiếu commit Live và lịch
sử **Deploys** sau khi lưu. Một lần tự triển khai từ `develop` cũng có thể
áp dụng cấu hình đang chờ. Xem [các chế độ lưu của Render](https://render.com/docs/configure-environment-variables).

Giá trị tham khảo trong Blueprint

| Biến | Giá trị |
| --- | --- |
| `SUPABASE_URL` | URL project Supabase giống Flutter |
| `SUPABASE_PUBLISHABLE_KEY` | Publishable key hoặc khóa `anon` còn hiệu lực của cùng project |
| `CORS_ORIGINS` | `[]` cho bản Android |
| `GEMINI_API_KEY` | Khóa Gemini cho chat và phân loại nhập liệu, nhập trong Render Environment |
| `GEMINI_MODEL` | `gemini-3.8-flash` |
| `GEMINI_INPUT_MODEL` | `gemini-3.1-flash-lite` |
| `GEMINI_FALLBACK_MODEL` | `gemini-3.6-flash`. Để trống nếu muốn tắt lần thử dự phòng. |
| `FPT_API_KEY` | Khóa FPT Cloud dành cho đọc hóa đơn, chỉ nhập trong Environment |
| `QWEN_BASE_URL` | `https://mkp-api.fptcloud.com/v1` |
| `QWEN_MODEL` | `Qwen2.5-VL-7B-Instruct` |
| `CLASSIFIER_DEVICE` | `cpu` |
| `CLASSIFIER_WARMUP` | `false` để bỏ qua nạp Model 1 khi khởi động |
| `CLASSIFIER_LORA_MERGE` | `false` |
| `CLASSIFIER_LORA_DIR` | `/weights/checkpoints/classifier_lora` |
| `CLASSIFIER_LORA_CACHE_DIR` | `/weights/cache/phobert-lora` |
| `HF_HUB_OFFLINE` | `1` để dùng cache có sẵn |

### Kiểm tra từng tính năng trước khi phát hành

Giữ `backend/.env` trên máy phát triển. Trên Render, đối chiếu từng tên biến
với [Environment](https://dashboard.render.com/web/srv-dceb9fk9v7es73afg9b0/env).
Chỉ thay biến của tính năng cần triển khai. Không nhập cả file, không thêm
`DATABASE_URL` của phiên quản trị và không thay khóa Supabase chỉ vì cùng URL.

| Tính năng | Cách kiểm tra |
| --- | --- |
| Supabase | Gửi `GET /auth/v1/settings` tới đúng project với khóa công khai trong header `apikey`. Nếu trả 401, giữ khóa đang hoạt động. HTTP 200 vẫn cần kiểm tra đăng nhập trong ứng dụng. |
| Model 1 | `GET /ready/ai` kiểm tra riêng PhoBERT + LoRA. Tầng `api` mặc định của Dockerfile không có thư viện ML và trọng số. Tầng `local-ai` cần gắn thêm adapter và cache. |
| Model 3 | [Chuẩn bị PhoWhisper](MODEL3_SETUP.md) trước khi build Android trên máy mới. Phần phiên âm chạy trên thiết bị. Phân loại bản chép lời dùng API nhập văn bản. |
| Model 4 | Đối chiếu cả ba biến FPT và Qwen. Sau khi deploy, thử một hóa đơn giả qua tài khoản thử nghiệm khi được phép sử dụng hạn mức. |

**Giới hạn của Model 1.** Ngày 13/12/2026, nhóm kiểm thử trên Docker Linux
với Python 3.13, 1 CPU, giới hạn RAM 2 GiB và trọng số gắn ở chế độ chỉ đọc.
Sau khi nạp API, khởi động PhoBERT + LoRA và phân loại một câu mẫu, tiến trình
dùng 898,4 MiB RAM (RSS). Riêng tham số đã chiếm 518,4 MiB, vượt mức 512 MB
của [Render Free](https://render.com/docs/compute-plans). Trước khi chọn tài
nguyên cho Model 1, cần đo thêm khi có nhiều yêu cầu đồng thời.

### Khi chuyển sang máy chủ đủ RAM

1. Dùng thư mục `backend` làm Docker build context và chọn target `local-ai`
   trong [Dockerfile](../backend/Dockerfile). Target này cài thư viện CPU.
2. Chuẩn bị [adapter và cache đúng phiên bản](../backend/app/infrastructure/ai/classifier/README.md)
   ngoài Git. Gắn hai thư mục ở chế độ chỉ đọc vào đúng hai đường dẫn
   `CLASSIFIER_LORA_DIR` và `CLASSIFIER_LORA_CACHE_DIR` trong bảng trên.
3. Chuyển các biến cần thiết vào kho cấu hình riêng của host mới. Đặt
   `CLASSIFIER_WARMUP=true` khi đã sẵn sàng. Giá trị `false` chỉ bỏ qua nạp
   lúc khởi động. Một yêu cầu nhập liệu vẫn có thể nạp model nếu đủ thư viện
   và trọng số.
4. Sau khi triển khai, kiểm tra `/health`, `/ready/ai` và các luồng đã đăng nhập
   trước khi đổi URL mặc định của Flutter. Đường dẫn API chỉ gồm host HTTPS,
   không thêm `/api/v1`. Giữ nguyên dự án Supabase.

### Cấu hình build tham khảo

| Mục | Giá trị |
| --- | --- |
| Branch | `develop` |
| Language / Runtime | Docker |
| Root Directory | Để trống |
| Dockerfile Path | `backend/Dockerfile` |
| Docker Build Context | `backend` |
| Docker Command | Để trống, dùng CMD của image |
| Health Check Path | `/health` |
| Instance Type | Free |

Docker CMD lắng nghe `0.0.0.0` và dùng biến `PORT` do Render cấp, mặc định
8000 khi chạy cục bộ. Không upload `.env` vào image. Android native không
cần CORS; thêm origin cụ thể nếu sau này phát hành web.

Sau khi service báo **Live**, mở URL service với `/health` và `/docs`.
`/health` chỉ xác nhận API đang chạy, không kiểm tra Supabase hoặc Redis.
Đối chiếu lịch sử migration với `backend/supabase/migrations` cho commit phát
hành. Không chạy lại toàn bộ schema trên database đang chứa dữ liệu.

V1 dùng API CRUD và Supabase Auth/Postgres. Worker Celery hiện chỉ có task
health, nên Blueprint chưa tạo Redis/worker. Khi thêm job nghiệp vụ, triển khai
worker và Redis riêng; Render không chạy cả Docker Compose như trên máy local.
Free service có thể ngủ khi không dùng, lần gọi đầu có thể chậm hoặc cần thử lại.

## 2. Khóa ký Android

Chạy từ thư mục `frontend`:

```powershell
.\scripts\initialize-android-signing.ps1 -KeytoolCommand 'C:\Program Files\Android\Android Studio\jbr\bin\keytool.exe'
```

Script tạo khóa ký riêng `android/kakeibo-release.jks` và mật khẩu ngẫu nhiên
trong `android/key.properties`; cả hai đã được gitignore. Sao lưu hai file ở nơi
riêng tư, dùng cùng khóa cho mọi phiên bản cập nhật. Không chạy script để ghi
đè khóa cũ. APK dùng application ID hiện tại `com.example.project_one`.
Đây là bản cài APK trực tiếp; trước khi lên Play Store cần chốt application ID.

## 3. Build APK với URL thật

Nếu dùng nhập giọng nói offline, chuẩn bị PhoWhisper và chạy
`frontend/scripts/prepare_voice_assets.py` theo README backend trước khi build.
Các file ONNX không nằm trong Git. API nhập liệu yêu cầu deploy code backend mới;
chỉ thay APK sẽ không tạo endpoint trên bản backend cũ.

Để build bản phát hành dùng dịch vụ của nhóm, chạy từ `frontend`:

```powershell
.\scripts\build-android-release.ps1 -ApiBaseUrl 'https://project1-lpw3.onrender.com'
```

URL chỉ chứa host, không thêm `/api/v1`. Script yêu cầu HTTPS và khóa ký riêng,
build APK release chung cho các kiến trúc Android, rồi lưu:

- `frontend/build/app/outputs/flutter-apk/app-release.apk`
- `frontend/build/releases/kakeibo-1.0.0+1.apk`
- File `.sha256` và `.json` bên cạnh APK ghi checksum, phiên bản và URL API.

Cài APK trên điện thoại bằng trình quản lý file hoặc `adb install -r <file.apk>`.
Nếu đã có bản dùng khóa debug, Android có thể từ chối cập nhật do khóa ký khác;
cần gỡ bản cũ trước khi cài. Gỡ app sẽ xóa session và dữ liệu cục bộ.
Đổi URL API cần build lại APK. Không đưa service role key vào app.

## 4. Cập nhật và rollback

Tăng version trong `frontend/pubspec.yaml`, giữ nguyên khóa ký và build lại.
Kiểm tra **Auto-Deploy** trước khi push hoặc merge vào `develop` vì có thể
kích hoạt deploy. Xác minh commit **Live** sau khi phát hành. Nếu cần rollback,
kiểm tra tương thích migration trước khi triển khai lại bản cũ. Giữ nguyên dữ
liệu Supabase và lưu APK trước đó cùng checksum để đối chiếu.

Tài liệu chính thức:
[Render Docker](https://render.com/docs/docker),
[Render Blueprint](https://render.com/docs/blueprint-spec),
[Flutter Android release](https://docs.flutter.dev/deployment/android).
