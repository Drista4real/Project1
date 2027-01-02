# Kiểm thử TV4

## API56–67

Cài các phụ thuộc kiểm thử backend của dự án và Newman 6 trong PATH. Chạy từ thư mục gốc bằng Python của môi trường backend, trong checkout thử không có tệp .env riêng.

```sh
python tests/coursework/tv4/run_tv4.py
python tests/coursework/tv4/run_tv4.py --api 67
```

Lệnh đầu chạy cả 12 collection. Lệnh thứ hai dùng riêng cho API67. Mỗi collection chạy trên một cổng loopback mới với FastAPI, fixture từ backend/tests/unit và dữ liệu trong bộ nhớ. Log và JUnit nằm ở newman/ cạnh script, lần chạy sau ghi đè tệp cùng tên.

22 ca chính dùng mã APIxx-yy. Các yêu cầu phụ chuẩn bị, đọc lại và dọn dữ liệu. Ở API67-03, chuỗi “TV4 unavailable” khiến provider giả lập trả lỗi 503. Kiểm tra lịch sử xác nhận tin người dùng được giữ lại và chưa có phản hồi mới. Xác thực, kho dữ liệu và provider đều được mô phỏng. Cần lượt tích hợp riêng để đối soát PostgreSQL.

## Flutter

Trong frontend dùng Flutter 3.47.7, chạy flutter pub get --enforce-lockfile rồi flutter test --no-pub --coverage. Hai tệp test/features/ai/tv4_*_test.dart kiểm tra lỗi, thử lại, hủy, xác nhận bản nháp và ghi âm giả lập.

## TC15 với Chrome

Trên [A8 `ca1352d`](https://github.com/Drista4real/Project1/commit/ca1352d25d4b78b5e7406381492289f3ba0851e8),
TC15 đã đạt **2/2 lượt** trên Chrome với hai tài khoản và hai ví thử riêng.
Mỗi ví bắt đầu ở 100.000 đ. Sau khi lưu khoản chi 60.000 đ và tải lại,
số dư còn 40.000 đ. Sau khi xóa và tải lại, số dư trở về 100.000 đ.
TC15 là một kịch bản chạy hai lượt, tách khỏi 7 ca smoke.

Xem [workflow TC15](../../../.github/workflows/tv4-tc15.yml) và
[hướng dẫn đọc bằng chứng](../../browser/README.md#tc15-trên-chrome-với-tài-khoản-thử).
Để chạy lại trên máy, dùng bản sao sạch, cấu hình
[`compose.ci.yaml`](../../browser/tc15/compose.ci.yaml) cùng Compose tích hợp,
Auth và API riêng trên `http://127.0.0.1`. Chuẩn bị hai tài khoản
`@example.test` đã hoàn tất thiết lập, mỗi tài khoản có một ví tên `TV4`
với 100.000 đ và sổ trống. Dùng Flutter 3.47.7, Chrome và ChromeDriver phù hợp.

Đặt `TV4_API`, `TV4_AUTH`, `TV4_ANON` (khóa công khai của môi trường thử),
`TV4_EMAIL`, `TV4_PASSWORD`, `TV4_EMAIL_2` và `TV4_PASSWORD_2` trong phiên chạy.
Nếu bỏ cặp thứ hai, script trên máy có thể dùng lại tài khoản đầu. Không đưa
giá trị vào mã nguồn. Sau khi chuẩn bị dịch vụ thử, chạy trong
[phiên PowerShell A8](../../../README.md#kiểm-thử-a8-trên-windows)
đã cài hai môi trường Python.

```powershell
Set-Location "$demo/frontend"
flutter pub get --enforce-lockfile
Set-Location $demo
& $py tests/browser/tc15/check_cors.py
if ($LASTEXITCODE) { throw 'CORS chưa đạt' }
& $webPy tests/browser/tc15/run_tc15.py
```

`check_cors.py` kiểm tra CORS bằng TestClient. `run_tc15.py` build vào
`frontend/build/tc15-web` và phục vụ trên cổng 5173. Nếu lượt đầu lỗi, pytest
dừng. Kiểm tra lại ví thử trước khi chạy lại. Bằng chứng nằm trong
`tests/browser/artifacts/tc15` theo thời gian UTC. Kiểm tra nội dung ảnh và log
trước khi chia sẻ.
