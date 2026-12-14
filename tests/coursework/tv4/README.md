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

Kịch bản đang chờ xác minh đầu cuối trên stack của TV3. Bộ smoke mặc định vẫn chạy riêng. Chỉ dùng checkout tạm, Auth và API riêng trên http://127.0.0.1 với cổng thử, tài khoản @example.test đã hoàn tất thiết lập, đúng một ví TV4 có 100.000 đ và sổ trống. Cài tests/browser/requirements.txt, Chrome và ChromeDriver phù hợp. Chuẩn bị phụ thuộc Flutter như trên.

Đặt TV4_API, TV4_AUTH, TV4_ANON (khóa công khai của môi trường thử), TV4_EMAIL và TV4_PASSWORD qua môi trường chạy. Không đưa giá trị vào mã nguồn. Từ gốc dự án, dùng Python backend để chạy lệnh đầu và Python Selenium để chạy lệnh sau.

```sh
python tests/browser/tc15/check_cors.py
python tests/browser/tc15/run_tc15.py
```

Lệnh đầu kiểm tra CORS bằng TestClient. Lệnh sau build vào frontend/build/tc15-web và phục vụ trên cổng 5173. Hai lượt Chrome kiểm tra đăng nhập, ghi chi 60.000 đ, tải lại với số dư 40.000 đ và xóa để khôi phục 100.000 đ. Nếu lượt đầu lỗi, pytest dừng để tránh dùng lại dữ liệu dang dở. Đặt lại ví thử trước khi chạy lại. Bằng chứng nằm trong tests/browser/artifacts/tc15 theo thời gian UTC. Kiểm tra nội dung ảnh và log trước khi chia sẻ.
