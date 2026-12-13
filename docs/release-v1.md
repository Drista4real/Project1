# Phát hành v1 trên Android và VPS

## 1. Backend trên VPS

Flutter dùng [API Kakeibo](https://kakeibozen.duckdns.org/docs) và Supabase Pro.
Mã nguồn triển khai lấy từ nhánh `develop` của `Drista4real/Project1`. Xem
[hướng dẫn vận hành VPS](../deploy/vps/README.md) để dựng máy mới, cập nhật
API và khôi phục bản cũ. Docker Compose chạy Caddy, FastAPI, Redis và Celery.
Caddy chuyển tiếp HTTPS đến `api:8000`.

Giữ cấu hình máy chủ trong `~/kakeibo/.env` dựa theo
[bản mẫu](../deploy/vps/.env.example). Không commit khóa, trọng số, keystore
hoặc `key.properties`. Khi phát hành web, khai báo các origin được phép trong
`CORS_ORIGINS`. Bản Android dùng `[]`.

### Kiểm tra trước khi phát hành

| Thành phần | Cách kiểm tra |
| --- | --- |
| API | [Health](https://kakeibozen.duckdns.org/health) trả HTTP 200 với `status=ok`. Kiểm tra cả `docker compose ps` trên VPS. |
| Supabase | Đối chiếu dự án và khóa publishable với Flutter. Xác nhận đăng nhập trong app và kiểm tra lịch sử migration của bản phát hành. Không chạy lại toàn bộ schema trên dữ liệu hiện có. |
| Model 1 | [Readiness](https://kakeibozen.duckdns.org/ready/ai) trả HTTP 200 với `status=ready`. Kiểm tra Docker target `local-ai`, adapter LoRA và cache PhoBERT nếu nhận 503. |
| Model 3 | [PhoWhisper](MODEL3_SETUP.md) phiên âm trên Android rồi gửi văn bản sang API. Kiểm tra các tệp model trong APK trước khi phân phối. |
| Model 4 | Đối chiếu `FPT_API_KEY`, `QWEN_BASE_URL`, `QWEN_MODEL`. Thử chụp và chọn ảnh hóa đơn trên môi trường kiểm thử riêng khi được phép dùng hạn mức. |

Ngày 13/12/2026, nhóm thử Docker Linux với Python 3.13, 1 CPU, giới hạn RAM
2 GiB và trọng số chỉ đọc. Sau khi nạp PhoBERT + LoRA và phân loại một câu
mẫu, tiến trình dùng 898,4 MiB RAM (RSS). Cần đo thêm khi có nhiều yêu cầu
đồng thời.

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

## 3. Build APK cho VPS

Gradle tự chuẩn bị PhoWhisper khi build Android. Nếu máy build không thể
tải tệp từ GitHub Releases, xem [hướng dẫn chuẩn bị thủ công](MODEL3_SETUP.md).
Kiểm tra các endpoint cần thiết trên VPS trước khi phát hành APK mới.

Chạy từ thư mục `frontend` sau khi đã cấu hình khóa ký.

```powershell
.\scripts\build-android-release.ps1 -ApiBaseUrl 'https://kakeibozen.duckdns.org'
python scripts/check_voice_apk.py build/app/outputs/flutter-apk/app-release.apk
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

## 4. Cập nhật và khôi phục

Tăng phiên bản trong `frontend/pubspec.yaml`, giữ nguyên khóa ký và lưu APK
trước đó cùng checksum. Sau khi merge vào `develop`, áp dụng riêng các thay
đổi backend theo [quy trình VPS](../deploy/vps/README.md). Kiểm tra tính
tương thích của migration trước khi quay về phiên bản cũ và giữ nguyên dữ liệu
Supabase.

Xem [hướng dẫn phát hành Android của Flutter](https://docs.flutter.dev/deployment/android).
