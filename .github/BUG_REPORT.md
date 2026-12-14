# Báo lỗi và kiểm lại trên Project1

[Mở mẫu báo lỗi](https://github.com/Drista4real/Project1/issues/new?template=bug_report.yml) · [Xem các lỗi đã ghi nhận](https://github.com/Drista4real/Project1/issues?q=is%3Aissue%20label%3Abug)

## Tiếp nhận và phân loại

1. Người phát hiện giữ kết quả trượt, SHA và log gốc. Với lỗi có sẵn, bổ sung mã ca và bằng chứng vào cùng issue. Ghi nguyên nhân của ca bị chặn, chỉ tính lỗi khi có sai lệch đã xác nhận.
2. Người tiếp nhận kiểm tra bước tái hiện trên môi trường thử riêng, xác định lỗi sản phẩm, kịch bản hay môi trường. Chỉ dùng dữ liệu thử. Loại bỏ khóa, thông tin phiên và dữ liệu cá nhân trước khi đưa lên GitHub.
3. Mẫu tự gắn nhãn `bug`. Người tiếp nhận xác nhận mức ảnh hưởng, ưu tiên và giao người xử lý bằng **Assignees**. Các lựa chọn trong biểu mẫu được lưu trong nội dung issue. Người tiếp nhận cập nhật nhãn phân loại khi chốt hoặc đổi mức.
4. Dùng số issue làm khóa chung, thêm tiền tố `BR-` và đệm tới ít nhất ba chữ số. Ví dụ, #24 tương ứng `BR-024`. Một lỗi có thể ảnh hưởng nhiều ca. Liệt kê các mã ca trong cùng một hồ sơ và chỉ đếm lỗi một lần.

| Quyết định | Cách chọn |
|---|---|
| Mức ảnh hưởng | Nghiêm trọng khi có nguy cơ mất hoặc sai dữ liệu trên diện rộng. Cao khi luồng chính bị chặn. Vừa khi chỉ một phần bị ảnh hưởng hoặc có cách tránh. Thấp khi chỉ ảnh hưởng hiển thị nhỏ. |
| Ưu tiên | P0 cần xử lý ngay để tiếp tục kiểm thử hoặc phát hành. P1 cần xử lý trong đợt hiện tại. P2 có thể lên lịch sau. |

Trong sổ **Bug report**, ghi ngày, người theo dõi và liên kết issue. Cột I chứa mã ca và SHA trượt. Cột N ghi bản sửa, O ghi kết quả kiểm lại, P liên kết issue và Q liên kết log. Gắn mã BR ngược về cột P của Testcase API, N của Testcase Screen hoặc M của Test Case. Tách người theo dõi trong sổ khỏi tài khoản được giao trên GitHub.

## Sửa lỗi và kiểm lại

Người sửa liên kết issue với SHA sửa hoặc PR và ghi cách kiểm tra. Nếu còn chờ kiểm lại, dùng `Refs #<số>` để giữ issue mở sau khi gộp. Cập nhật sổ sang **Chờ kiểm lại**. Giữ nguyên bằng chứng trước sửa.

Người khác chạy lại đúng ca từng trượt trên bản đã sửa và kiểm tra các luồng liên quan. Ghi rõ ai thực hiện, ai đăng bằng chứng, công cụ, SHA và kết quả. Với CI, ghi cả run, job và lần chạy. Xác nhận bài kiểm thử liên quan thật sự có mặt và đã chạy. Phân biệt kết quả CI, kiểm lại độc lập và review mã nguồn.

Sao chép mẫu dưới đây vào issue khi có kết quả.

```text
Mã lỗi và mã ca
Người sửa và liên kết commit hoặc PR
SHA trượt và bằng chứng gốc
SHA kiểm lại, môi trường, ngày giờ
Người kiểm lại và người đăng log
Thao tác, kỳ vọng và kết quả thực tế
Hồi quy liên quan, kết quả và liên kết log
Quyết định, người xác nhận và ngày
```

- **Đạt** — Khi có đủ bằng chứng, người phụ trách xác nhận, đóng issue với lý do hoàn tất và đồng bộ sổ. Ghi riêng từng bản chạy.
- **Trượt** — Đính kèm bằng chứng mới, giữ mở hoặc mở lại cùng issue và giao lại người xử lý.
- **Bị chặn** — Ghi điều kiện còn thiếu và giữ trạng thái chờ. Với hồ sơ lịch sử thiếu thông tin, ghi rõ giới hạn và giữ nguyên lịch sử.

Khi tổng hợp, đối chiếu tổng số ca với tổng bốn trạng thái. Số ca đã chạy bằng số đạt cộng số trượt. Đếm số lỗi theo mã BR duy nhất. Một lượt kiểm lại đạt vẫn phải truy được về lần trượt ban đầu.
