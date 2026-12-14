# Kiểm thử TV2

Unit test Python, độ phủ nhánh và thiết kế hộp trắng cho `select_current_plan`.

## Phạm vi

Phạm vi đo là `backend/app`, chỉ mã Python. Không cộng số liệu Flutter, Java hay SQL vào coverage.py.

B2 chỉ thêm và sửa test trong `backend/tests/unit`, không đổi mã sản phẩm. `backend/` giống hệt nhau giữa `d056d37` và `89f9fce`, nên số đo của hai bản này có thể so sánh trực tiếp.

## Chạy lại

Chạy trong `backend/` bằng Python 3.12, đã cài `requirements-dev.txt` và `requirements-classifier.txt`:

```sh
python -m ruff check app tests
python -m coverage run --branch --source=app -m pytest -q --junitxml=backend-junit.xml
python -m coverage json -o coverage.json
python -m coverage html -d coverage-html
```

Chạy riêng ca chọn kế hoạch để demo:

```sh
python -m pytest tests/unit/test_current_plan.py -q
```

## Kết quả

| Lượt | Bản đo | Test | Câu lệnh | Nhánh |
| --- | --- | --- | --- | --- |
| B1 | `d056d37` | 3.531 đạt, 0 lỗi, 0 bỏ qua | 4.893/5.243 = 93,32% | 1.168/1.344 = 86,90% |
| B2 | `89f9fce` + test TV2 | 3.576 đạt, 0 lỗi, 0 bỏ qua | 4.980/5.243 = 94,98% | 1.216/1.344 = **90,48%** |

Môi trường: Python 3.12.10, pytest 9.1.1, coverage.py 7.17.0, Ruff đạt. Yêu cầu là độ phủ nhánh lớn hơn 90%. Ngưỡng này cần ít nhất 1.210 nhánh, nên chỉ còn dư 6 nhánh. Nếu đổi `backend/app`, phải đo lại.

Tệp gốc nằm trong `evidence/`. `uncovered-branches.md` liệt kê 128 nhánh còn thiếu.

## Test bổ sung ở B2

| Tệp | Nội dung |
| --- | --- |
| `test_budget_plan_repository.py` | RPC không trả dòng, 404 khi thiếu kế hoạch, giới hạn theo pillar, xung đột proposal và confirmation |
| `test_community_repository.py` | Cập nhật bài đã có, trùng khóa do tranh chấp, insert rỗng, like và comment không hợp lệ |
| `test_current_plan.py` | Kế hoạch tương lai đứng một mình, ngày cuối còn hiệu lực và ngày kế tiếp hết hạn |
| `test_parse_audio.py`, `test_plan_spending.py` | Audio rỗng, biên độ dài văn bản, thời điểm không có múi giờ, ngày không có phân bổ |
| `test_chat_tools_branches.py` | Giá trị goal tùy chọn, cắt khoảng trắng lựa chọn, registry thiếu handler, schema helper |
| `test_transaction_parser_branches.py` | Classifier cục bộ, fallback theo quy tắc, giới hạn lô, client đám mây giả lập, xác thực danh mục |

Các test AI dùng classifier giả, `AsyncMock` hoặc test double. Chúng xác minh nhánh xử lý, validation và fallback, không gọi model hay provider thật. Kết quả không nói gì về accuracy hay Macro F1 của model.

## CFG và bảng quyết định

`select_current_plan_cfg.svg` vẽ hàm trong `backend/app/domain/budget_plan.py`. Một kế hoạch được chọn khi đủ ba điều kiện: trạng thái là ACTIVE hoặc REBALANCED, `start_date <= today`, và `today <= end_date`. Ngày cuối là `start_date + duration_days - 1` và vẫn hợp lệ. Trong các ứng viên, hàm lấy cặp `(start_date, id)` lớn nhất. Không có ứng viên thì trả `None`. Độ phức tạp V(G) = 5.

`select_current_plan_decision_table.csv` có 10 quy tắc và nối với các ca trong bảng phân công:

| Ca | Test |
| --- | --- |
| TC08 | `test_23_59_in_vietnam_is_still_the_last_day`, `test_00_00_in_vietnam_is_the_next_day`, `test_a_plan_is_current_on_its_last_valid_day`, `test_a_plan_is_not_current_the_day_after_its_last_valid_day` |
| TC09 | `test_a_tie_on_start_date_picks_the_larger_id` |
| TC22 | `test_a_future_plan_alone_means_there_is_no_current_plan` |
| TC24 | `test_other_statuses_are_never_current[CANCELLED]` |
