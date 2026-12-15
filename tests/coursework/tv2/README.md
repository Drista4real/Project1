# Kiểm thử TV2

Unit test Python, độ phủ nhánh, thiết kế hộp trắng cho `select_current_plan`, kiểm thử API44–55 và phần AI.

| Tệp | Nội dung |
| --- | --- |
| `uncovered-branches.md` | 106 nhánh chưa phủ, lý do và mức rủi ro (B5) |
| `select_current_plan_cfg.svg`, `.png` | CFG có số nút, ca kiểm thử trên cạnh và 5 đường cơ sở (B3) |
| `select_current_plan_decision_table.csv` | Bảng quyết định 10 quy tắc (B3) |
| `build_tv2.py`, `run_tv2.py` | Sinh và chạy 12 collection API44–55 (B4) |
| `collections/`, `TV2.postman_environment.json`, `fixtures/` | Collection Postman v2.1, environment chỉ có token thử cục bộ, ảnh hóa đơn mẫu |
| `api_cases.csv` | 81 ca để chép vào Testcase API |
| `AI.md`, `ai-pipeline.mmd` | Huấn luyện Model 1, luồng API và đối chiếu SR_005 (B4, B6) |
| `evidence/` | JUnit, coverage.json của pytest (đo ngày 14/12/2026 tại SHA `7a810af`), JUnit Newman và bảng kết quả. Báo cáo HTML `coverage-html/` (5 MB) không còn theo dõi trong Git (đã thêm vào `.gitignore`): bản làm bằng chứng được lưu trên Drive, và CI tự sinh rồi tải lên artifact của workflow Backend Java E2E. Tạo lại bằng `python -m coverage html -d coverage-html` |

## Unit test và độ phủ

Phạm vi đo là `backend/app`, chỉ mã Python. Không cộng Flutter, Java hay SQL vào coverage.py. Phần TV2 chỉ thêm test, không đổi mã sản phẩm. `backend/` giống hệt nhau giữa `d056d37` và `89f9fce`.

Chạy trong `backend/` bằng Python 3.12, đã cài `requirements-dev.txt` và `requirements-classifier.txt`:

```sh
python -m ruff check app tests
python -m coverage run --branch --source=app -m pytest -q --junitxml=backend-junit.xml
python -m coverage json -o coverage.json
python -m coverage html -d coverage-html
python ../tests/backend-e2e/docker/check_branch_coverage.py coverage.json
```

Lệnh cuối chỉ đạt khi độ phủ nhánh lớn hơn hẳn 90%. Chạy riêng ca chọn kế hoạch để demo: `python -m pytest tests/unit/test_current_plan.py -q`.

| Lượt | Bản đo | Test | Câu lệnh | Nhánh |
| --- | --- | --- | --- | --- |
| B1 | `d056d37` | 3.531 đạt | 4.893/5.243 = 93,32% | 1.168/1.344 = 86,90% |
| B2 | `89f9fce` + 45 test | 3.576 đạt | 4.980/5.243 = 94,98% | 1.216/1.344 = 90,48% |
| B5 | B2 + 18 test Auth | **3.594 đạt**, 0 lỗi, 0 bỏ qua | 4.992/5.243 = **95,21%** | 1.227/1.344 = **91,29%** |
| B7 | B5 + 12 test cho `domain/management.py` và `repositories/transactions.py` | **3.606 đạt**, 0 lỗi, 0 bỏ qua | 5.006/5.243 = **95,48%** | 1.238/1.344 = **92,11%** |

Bản đo chốt: SHA `7a810af` (nhánh `dev-Huy`), 3.606 test đạt, 1.238/1.344 nhánh = 92,11%, ruff sạch. Chạy lại ngày 14/12/2026 trên venv sạch ra đúng số B7 và `check_branch_coverage.py` báo đạt. XML và JSON nằm ở `evidence/`.

Môi trường: Python 3.12.10, pytest 9.1.1, coverage.py 7.17.0. Ngưỡng lớn hơn 90% cần ít nhất 1.210 nhánh, hiện dư 28 nhánh (B7). Nếu đổi `backend/app`, phải đo lại.

Test đã thêm:

| Tệp | Nội dung |
| --- | --- |
| `test_budget_plan_repository.py` | RPC không trả dòng, 404 khi thiếu kế hoạch, giới hạn theo pillar, xung đột proposal và confirmation |
| `test_community_repository.py` | Cập nhật bài đã có, trùng khóa do tranh chấp, insert rỗng, like và comment không hợp lệ |
| `test_current_plan.py` | Kế hoạch tương lai đứng một mình, ngày cuối còn hiệu lực và ngày kế tiếp hết hạn |
| `test_parse_audio.py`, `test_plan_spending.py` | Audio rỗng, biên độ dài văn bản, thời điểm không có múi giờ, ngày không có phân bổ |
| `test_chat_tools_branches.py` | Giá trị goal tùy chọn, cắt khoảng trắng lựa chọn, registry thiếu handler, schema helper |
| `test_transaction_parser_branches.py` | Classifier cục bộ, fallback theo quy tắc, giới hạn lô, client đám mây giả lập, xác thực danh mục |
| `test_user_context.py` | Ánh xạ lỗi Auth và PostgREST sang 401, 403, 409, 422, 503 mà không lộ chi tiết |

Test AI dùng classifier giả, `AsyncMock` hoặc test double. Chúng xác minh nhánh xử lý và fallback, không đo độ chính xác của model.

## CFG và bảng quyết định

Một kế hoạch được chọn khi đủ ba điều kiện: trạng thái ACTIVE hoặc REBALANCED, `start_date <= today`, `today <= end_date`. Ngày cuối là `start_date + duration_days - 1` và vẫn hợp lệ. Trong các ứng viên, hàm lấy cặp `(start_date, id)` lớn nhất, không có thì trả `None`. V(G) = 5.

Ba điều kiện nằm trong một list comprehension nối bằng `and`, nên coverage.py không tính chúng là nhánh. Vì vậy bằng chứng phủ nhánh của hàm là 5 đường cơ sở, mỗi đường có một test:

| Đường | Ca | Test |
| --- | --- | --- |
| P1 danh sách rỗng | | `test_no_plan_means_no_current_plan` |
| P2 trạng thái đóng | TC24 | `test_other_statuses_are_never_current[CANCELLED]` |
| P3 chưa bắt đầu | TC22 | `test_a_future_plan_alone_means_there_is_no_current_plan` |
| P4 đã hết hạn | TC08 | `test_a_plan_is_not_current_the_day_after_its_last_valid_day`, `test_00_00_in_vietnam_is_the_next_day` |
| P5 hợp lệ, chọn max | TC08, TC09 | `test_a_plan_is_current_on_its_last_valid_day`, `test_23_59_in_vietnam_is_still_the_last_day`, `test_a_tie_on_start_date_picks_the_larger_id` |

API51-01 và API51-02 kiểm tra cùng các quy tắc qua HTTP.

## API44–55

Mỗi API có một collection độc lập. `run_tv2.py` dựng FastAPI thật trên cổng loopback mới cho từng collection, rồi chạy bằng Newman 6. Routing, validation, các route nhập liệu và service kế hoạch là mã thật. Supabase Auth, kho kế hoạch và nhà cung cấp AI được thay bằng bản giả lập trong bộ nhớ, nên không request nào rời máy.

Từ gốc repo, bằng Python của môi trường backend:

```sh
python tests/coursework/tv2/build_tv2.py
python tests/coursework/tv2/run_tv2.py
python tests/coursework/tv2/run_tv2.py --api 47
```

Lệnh đầu sinh lại collection và `api_cases.csv` sau khi sửa ca. Log, JUnit và `testcase-api-results.csv` nằm ở `newman/`.

Kết quả ngày 14/12/2026: 12/12 collection đạt, 81 ca, 95 request, 229 assertion, 0 lỗi. Có 31 ca 2xx, 48 ca 4xx và 2 ca 5xx có kiểm soát.

| API | Ca | Điểm chính |
| --- | --- | --- |
| API44 text | 8 | Bản nháp không có id, tiền mơ hồ, BVA 1 và 2000 ký tự, chỉ có khoảng trắng |
| API45 audio | 8 | BVA 0,25 giây và 20 giây, im lặng không gọi đám mây, 415, 401, 503 khi nhà cung cấp quá thời gian |
| API46 receipt | 8 | Qwen đọc được, Gemini đọc lại, cả hai lỗi thì 503, sai định dạng, ảnh rỗng |
| API47 tạo kế hoạch | 10 | Số tiền đúng, BVA 0, 365, 366 ngày, idempotency, chặn `user_id`, đọc lại tổng kế hoạch |
| API48 danh sách | 10 | Lọc kế hoạch mở, BVA limit 0, 1, 100, 101, cách ly người dùng |
| API49 xem trước | 5 | BVA chi được bằng 0 và 0,01, không lưu |
| API50 gợi ý thiết lập | 6 | BVA lệch ngày ±1 và ±2 |
| API51 kế hoạch hiện hành | 3 | Bỏ qua kế hoạch đã hủy và tương lai, trả `null` khi chỉ có kế hoạch tương lai |
| API52–54 đọc theo id | 5 mỗi API | 404, 422, cách ly người dùng |
| API55 mô phỏng mua | 8 | Ba mức SAFE, WARNING, CRITICAL theo bảng quyết định, 409 khi không phải kế hoạch hiện hành |

Giới hạn: DB là bộ nhớ trong tiến trình, nên các ca này không chứng minh RLS hay ràng buộc PostgreSQL. Phần đó thuộc Java IT của TV3. API47–55 không có ca 5xx vì service kế hoạch không gọi dịch vụ ngoài. Lỗi dữ liệu 503 được kiểm ở `test_user_context.py`.

## CI

`tests/backend-e2e/docker/backend-checks.Dockerfile` chạy pytest dưới coverage.py có đo nhánh, luôn ghi `coverage.json` và `coverage-html/` vào `/reports`, rồi chạy `check_branch_coverage.py`. Gate trượt khi độ phủ nhánh nhỏ hơn hoặc bằng 90%. Workflow Backend Java E2E đã tải `/reports` lên artifact.
