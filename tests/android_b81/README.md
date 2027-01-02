# B8.1 · Nhập nhanh AI trên Android

Bộ hồi quy TV1 cho 10 mã UI05-01 đến UI05-10, màn hình SR_005. Mặc định bộ kiểm thử build ứng dụng tại HEAD của checkout chứa script. Kết quả được ghi riêng cho từng lượt.

## Chạy trên Windows

Dùng một bản checkout sạch của phiên bản cần kiểm thử. Mở PowerShell 7 ở gốc kho mã. Cần khoảng trống cho APK, mô hình, máy ảo và Docker. Môi trường TV1 dùng Flutter 3.47.7, JDK 21, Python 3.11, Docker Desktop Linux với Compose v2, Android SDK có platform-tools, cmdline-tools/latest, emulator hỗ trợ gRPC và ảnh `system-images;android-35;default;x86_64`. Cần bật tăng tốc ảo hóa. Đặt `ANDROID_HOME` trỏ tới SDK, cấu hình Flutter và `JAVA_HOME` theo máy chạy. SDK và mô hình dùng [hướng dẫn chung của dự án](../../docs/MODEL3_SETUP.md).

```powershell
python -m venv .venv-b81
$python = (Resolve-Path .venv-b81/Scripts/python.exe).Path
& $python -m pip install -r tests/android_b81/requirements.txt
$evidence = Join-Path $env:TEMP ("B81-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
pwsh -NoProfile -File tests/android_b81/start.ps1 -OutputDir $evidence -Python $python
$runResult = $LASTEXITCODE
& $python -X utf8 tests/android_b81/verify.py $evidence
Get-Content "$evidence/results.csv" -Encoding utf8
Write-Host "Exit code UI = $runResult"
```

- Để thử commit khác, tạo worktree sạch bằng `git worktree add --detach ../b81-target <SHA>` và thêm `-AppRoot ../b81-target` vào lệnh chạy `start.ps1`. Chuẩn bị mô hình ở worktree đó. Script dùng frontend, backend và Compose tại đó, kiểm tra SHA trước và sau khi build, rồi ghi SHA vào `run.json` và từng `record.json`.
- Chạy kiểm thử logic báo cáo và thời gian chờ bằng `python -m unittest discover -s tests/android_b81 -p test_runner.py` sau khi cài requirements. Các bài này không cần máy ảo.
- Có thể thêm `-Offline` nếu Flutter đã lưu đủ gói và đã chuẩn bị PhoWhisper. Tham số này chỉ áp dụng cho `flutter pub get`. Gradle, Docker và mô hình vẫn cần nguồn cục bộ hoặc mạng.
- Nếu chưa có mô hình, dùng hai lệnh trong [hướng dẫn đóng gói model](../../frontend/assets/models/phowhisper-tiny/README.md) trước khi chạy. Dự án kiểm tra mã băm các tệp mô hình.
- Chạy tuần tự trên một máy. Để trống cổng 18150–18152, 5584–5585 và 8584. Tên Compose `b81tv1-95d7` dành riêng cho lượt này. Script từ chối chạy nếu đã có tài nguyên Docker cùng tên hay `.env.ci` sẵn có.
- Lệnh tạo AVD mới `TV1_B81` không cửa sổ, Android 15 API 35 x86_64, kích thước thử 720 × 1700, mật độ 280. Script chạy APK debug với API và Auth trỏ về máy thử qua ADB reverse. Không cài vào điện thoại cá nhân. Chỉ đặt lại ứng dụng trong AVD vừa tạo.
- API, Auth và PostgreSQL khởi động theo Compose của backend-e2e và TC15. Dữ liệu được tạo trong ví thử riêng 100.000 đ. Bộ kiểm thử không cần khóa VPS, Supabase dùng chung hay micro thật.
- `start.ps1` dừng AVD, dọn volume thử và tệp môi trường do nó tạo. Nếu cần giải phóng dung lượng sau khi kiểm tra, chỉ xóa thư mục AVD tạm in ở cuối lệnh. Giữ lại thư mục kết quả.

## Cách đọc kết quả

`run.py` gọi Android UI Automator để đọc cây giao diện bằng `uiautomator dump`. ADB thao tác theo vị trí của phần tử, chụp màn hình và điều khiển ứng dụng. `device.py` dùng Android Emulator Controller gRPC để đưa văn bản vào clipboard máy ảo và phát mẫu âm thanh. `fixture.py` giới hạn đích về localhost, tạo phiên đăng nhập thử, kiểm tra trạng thái API và SQL rồi ghi log đã loại thông tin xác thực.

| Mã UI05 | Thao tác và kỳ vọng |
|---|---|
| 01 | Nhập đúng ba dấu cách. Nút xem phải vô hiệu, không có nháp hay yêu cầu phân tích. |
| 02 | Dán “ăn trưa 65k”, đặt tiêu điểm để mở bàn phím. Sau lần bấm đầu, kiểm tra lặp tối đa 6 giây để tìm nháp 65.000 đ. Nếu cần bấm lại, lưu cả hai thời điểm, giữ kết quả lần đầu. |
| 03 | Đổi tiền nháp sang 60.000 đ. Kiểm danh mục Ăn uống & Đi chợ trước và sau khi áp dụng. |
| 04 | Lưu một lần. Kiểm POST 201, sổ có đúng một khoản 60.000 đ và số dư còn 40.000 đ. Chỉ dọn giao dịch thử sau khi đã đọc trạng thái ví và xác nhận ví ban đầu sạch. |
| 05 | Nhận dạng tại máy từ vi0.wav, kiểm cụm “ăn trưa”, nháp 65.000 đ và một lần API44. |
| 06 | Tạm làm mô hình trên bản cài thử không đọc được. API45 giả lập trả câu nói. API44 thật nhận allow_cloud=false. Khôi phục quyền ngay trong finally. |
| 07 | Thu im lặng. Có thông báo và lựa chọn nhập thủ công, không phát sinh nháp. |
| 08 | Chọn B8.png. API46 giả lập trả một nháp 60.000 đ ngày 12/12/2026. |
| 09 | Chọn ảnh và nhận HTTP 503 giả lập. Có thông báo và lối nhập thủ công, không tạo nháp. |
| 10 | Tạo nháp rồi hủy bộ chọn tệp Android. Nội dung, nháp và số dư giữ nguyên, không gửi ảnh. |

Các ca 02–04 dùng chung nháp. Khi 02 trượt do #174, lần bấm lại chỉ tạo điều kiện cho 03–04. Mỗi ca có hai mốc API và SQL. Một vòng đầy đủ có 10 ID, không tính các ảnh hoặc lần bấm lại thành ca mới.

### Phạm vi và dữ liệu thử

Hai tệp mẫu lấy từ gói B8 gốc. `vi0.wav` là giọng tổng hợp An, tốc độ thường, không chứa lời ghi âm của người thật. `B8.png` là ảnh hóa đơn giả lập. B8.1 chỉ dùng mẫu tốc độ thường ở 05. Kết quả không đại diện cho độ chính xác trên mọi giọng nói hay chất lượng OCR thực tế. Hai ca đã ghi nhận trên A8 là [BR-173](https://github.com/Drista4real/Project1/issues/173) và [BR-174](https://github.com/Drista4real/Project1/issues/174). Script giữ kỳ vọng nghiệp vụ gốc, không mặc định cho qua lỗi đã biết.

### Tệp đầu ra

- `run.json` lưu SHA ứng dụng và SHA-256 của APK đã build và đã cài. APK có thể khác mã băm giữa các lần do cấu hình và khóa thử thay đổi.
- `UI05-*/record.json` ghi thời gian, kết quả, luồng API, trạng thái ví và giao dịch trước và sau. Ảnh PNG và văn bản từ cây giao diện lưu cạnh kết quả. Ở ca 02, xem `keyboard.png`, `first.png` rồi `retry.png` nếu có. Ở ca 05, xem `review.png` và trường transcript.
- `results.csv` so sánh với B8. BR là mã tham chiếu lịch sử. `junit.xml` phản ánh trạng thái thực tế. Mã thoát 0 khi cả bộ đạt, 1 khi có ca trượt hoặc lỗi. Khi vòng chạy bị gián đoạn, báo cáo giữ các ca đã hoàn tất. Xem cột Ghi chú để tìm lỗi chụp màn hình, đọc trạng thái hoặc dọn ví. Ô trống ở cột số dư hay số giao dịch cho biết không lấy được dữ liệu.
- `verify.py` chỉ kiểm bằng chứng đã lưu, gồm SHA-256, 10 ID, CSV với JUnit và 20 mốc đối soát. Nó có thể trả 0 cả khi JUnit còn lỗi nghiệp vụ. `final.json` ghi nhận ví thử sau khi hoàn nguyên.
