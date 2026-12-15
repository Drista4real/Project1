# Kiểm thử hệ thống Kakeibo Zen

Rà soát ngày **17/10/2026**; công việc và tiêu chí nghiệm thu được theo dõi ở
[issue #21](https://github.com/Drista4real/Project1/issues/21).
Tài liệu này hướng dẫn chạy và giải thích phạm vi các bộ test trong repo.

## Hiện có và phần bổ sung

| Loại kiểm thử | Bộ test / cách chạy | Phạm vi và giới hạn |
| --- | --- | --- |
| Unit Python | `backend/tests/unit`, `classifier` | Logic/config/model adapter; classifier cần dependencies ML |
| API trong tiến trình | `backend/tests/api` qua pytest | FastAPI validation, parser và service; nhiều ca thay Auth/repository bằng fake, không chứng minh DB thật hoạt động |
| Integration / API E2E | `tests/backend-e2e`, Java + REST Assured | HTTP thật qua FastAPI → Supabase Auth/PostgREST → PostgreSQL; migration, trigger, CRUD, precision tiền, hoàn số dư, chuyển ví, RLS và cách ly người dùng |
| Integration text ingestion mới | `IngestionIT.java` | JWT thật → parser → bản nháp chưa lưu → người dùng sửa/xác nhận → lưu → đối soát số dư → xóa; từ chối input lỗi và truy cập chéo người dùng |
| Postman thủ công | `postman/collections/Kakeibo API` | Thư viện request Native Git; thêm thư mục `07 - Nhập liệu AI`; gửi từng request, không chạy cả thư viện bằng Runner |
| Postman regression mới | `postman/ci/regression.postman_collection.json` | 28 request có thứ tự, user/ví riêng, đăng nhập/refresh, contract bản nháp, 401/404/422, tạo/sửa/xóa và đối soát tiền; chạy trong stack tạm bằng Postman CLI |
| Flutter unit/widget | `frontend/test` | Cubit, repository mapping, form, review AI, lỗi và retry; dùng fake dữ liệu, chưa phải E2E trên điện thoại với backend thật |
| Selenium browser smoke mới | `tests/browser`, `.github/workflows/selenium-web.yml` | Build Flutter web một lần → Chrome/Edge/Firefox → gate tổng hợp; tải app, navigation/reload, login/register và validation; chưa có backend/Auth thật. Xem [hướng dẫn pipeline](../tests/browser/README.md), [issue #22](https://github.com/Drista4real/Project1/issues/22) |
| Dataset integrity | `tests/datasets` | Taxonomy, chia nhóm, chống rò rỉ train/validation/test; không thay thế đánh giá model trên dữ liệu thật |
| Android build mới trong CI | `.github/workflows/frontend.yml` | Build debug kiểm tra Dart/Gradle/plugin; checkout CI không có model ASR sinh cục bộ, nên build này không chứng minh voice offline hoạt động |

Postman và CI/CD là công cụ/cách chạy, không phải các mức kiểm thử riêng.
Postman có thể kiểm tra smoke, contract và integration; CI tự chạy các bộ test
khi mã thay đổi. Đã có nhiều kiểm thử ngoài unit trong repo, cần mở rộng theo
rủi ro nghiệp vụ thay vì viết lại toàn bộ bằng công cụ khác.

## Chạy kiểm tra

Từ thư mục `backend`, dùng môi trường dev đã cài dependencies:

```powershell
.\.venv\Scripts\python.exe -m ruff check app tests
.\.venv\Scripts\python.exe -m pytest tests/api tests/unit -q
.\.venv\Scripts\python.exe -m pytest -q
```

Lệnh cuối bao gồm ML tests, cần requirements classifier. Không bỏ
qua lỗi thiếu dependency để báo toàn bộ backend đã đạt. CI backend sử dụng
lockfile đầy đủ trong container `backend-checks`.

Từ thư mục `frontend`:

```powershell
flutter pub get --enforce-lockfile
flutter analyze --no-pub
flutter test --no-pub --coverage
flutter build apk --debug --no-pub
```

Workflow Flutter ghim SDK **3.41.3**, Java **17**, chạy trên Ubuntu 24.04; upload
test log và coverage ngay cả khi bước sau thất bại. Không phát hành APK debug
thành bản release. Bản có voice cần model thật và manifest được xác minh bằng
`frontend/scripts/prepare_voice_assets.py` trước build, rồi kiểm tra trên thiết bị.

Cả bốn workflow CI chỉ chạy theo sự kiện push trên `main` và `develop`.
Khi mở, mở lại hoặc cập nhật PR từ bất kỳ nhánh nào, CI vẫn chạy theo
sự kiện `pull_request`. Cả hai sự kiện đều áp dụng bộ lọc đường dẫn riêng
của từng workflow. Có thể chạy thủ công bằng `workflow_dispatch`.

Java và Postman chạy trong **GitHub Actions → Backend Java E2E**.
Xem [hướng dẫn stack](../tests/backend-e2e/README.md).
Mỗi job sinh credential riêng, không dùng `.env` production, không mở cổng host,
luôn thu báo cáo và xóa container/volume. Java và Postman có JUnit XML trong
artifact `backend-java-e2e-<run_id>-<attempt>`; lỗi test giữ workflow thất bại.

CI dùng Postman CLI **1.75.0**. JSON v2.1 cho phép xuất JUnit;
[YAML v3 hiện chỉ hỗ trợ CLI reporter](https://learning.postman.com/docs/postman-cli/postman-cli-reporters).
[Newman đã ngừng duy trì và không đọc Native Git v3](https://learning.postman.com/docs/reference/newman-cli/command-line-integration-with-newman).
Collection CI không có cloud ID, không login Postman hay đồng bộ kết quả lên
workspace; environment credential chỉ tồn tại trong container rồi được xóa.

## Những kiểm thử vẫn cần thêm

| Ưu tiên | Kiểm thử | Điều kiện và kết quả cần xác minh |
| --- | --- | --- |
| P0 | Mobile E2E với backend thật | Dùng `integration_test` + emulator/thiết bị và Supabase thử nghiệm: đăng nhập → nhập tay/text → review → lưu → ví/báo cáo → sửa/xóa; khởi động lại vẫn đọc đúng; user khác không nhìn thấy dữ liệu |
| P0 | Đường lỗi Auth/network | Hết hạn JWT/refresh bị thu hồi, logout/login đổi user không lộ cache; Supabase timeout/429/5xx; mất mạng khi lưu, thử lại không ghi trùng, UI thể hiện đúng trạng thái |
| P1 | Đồng thời và tính toàn vẹn tiền | Hai request sửa cùng giao dịch, ghi song song cùng ví, xóa/sửa khi đang lưu; kiểm tra xung đột và đối soát transaction/account/profile sau mọi thao tác |
| P1 | Queue và chịu lỗi AI | Sau khi triển khai job thật: Redis/Celery thật, worker restart, retry/backoff 429/timeout, payload JSON sai, job trùng, hết retry, giao dịch đã sửa/xóa; không ghi đè dữ liệu người dùng đã xác nhận |
| P1 | Contract receipt/job | Kiểm tra auth và giới hạn upload cho receipt. Thêm kiểm thử job khi có route trạng thái. |
| P1 | Model/thiết bị/cloud smoke | Model thật + bộ dữ liệu độc lập đã khử thông tin nhạy cảm: ASR WER/RTF/offline/quyền mic, VLM JSON và số học, classifier F1/fallback; cloud chạy riêng có giới hạn chi phí |
| P1 | Load/stress/soak | Workload user đã đăng nhập, transaction/overview/AI đo riêng; tăng tải đến 300 user, ghi RPS, p50/p95/p99, timeout, 4xx/5xx, CPU/RAM/DB connections và đối soát tiền; 500 RPS và 0% 5xx hiện là mục tiêu, chưa có bằng chứng đạt |
| P1 | Security regression | Bổ sung token hết hạn/chữ ký sai, mass assignment mọi resource, truy cập liên kết chéo user, input/upload quá cỡ, CORS theo cấu hình triển khai; kiểm tra dependency/secret trên CI |
| P1 | Triển khai và rollback | Staging tách biệt, migration từ schema phiên bản trước có dữ liệu, smoke sau deploy với user thử nghiệm, rollback image và phục hồi backup; kiểm tra model manifest trước phát hành |
| P2 | Accessibility/giao diện | Semantics, text scale, contrast, bàn phím, tablet/mobile; golden test cho màn ổn định; không thay widget test hiện có |

Flutter [phân biệt unit/widget và integration test trên ứng dụng thật](https://docs.flutter.dev/testing/overview).
Việc thêm `integration_test` mà vẫn fake toàn bộ backend không đủ để xác nhận
luồng toàn hệ thống.

## CI và CD

GitHub Actions kiểm tra backend/E2E, dataset, Flutter và trình duyệt.
Merge vào `develop` không tự cập nhật VPS. Sau khi kiểm tra kết quả CI,
thực hiện [quy trình triển khai và khôi phục trên VPS](../deploy/vps/README.md).

Workflow `CI gate` chạy trên mọi PR. Dựa vào các file thay đổi và bộ lọc
`pull_request.paths`, gate chờ SonarCloud và các job tương ứng trên đúng
commit của PR. Ví dụ, sửa `frontend/supabase/` cần cả backend, Flutter và
Selenium. PR chỉ sửa tài liệu vẫn phải chờ SonarCloud. Gate kiểm tra lại
sau 15 giây trước khi báo đạt. Job bắt buộc bị bỏ qua, lỗi hoặc bị hủy
sẽ chặn PR. Thiếu kết quả sau 40 phút cũng bị chặn.

Khi thêm workflow PR, cập nhật tên job kết thúc trong
[`ci_gate.py`](../.github/scripts/ci_gate.py) và chạy
`python -m unittest discover -s .github/scripts` với PyYAML 6.0.3.
Chủ repo có thể nhập
[ruleset mẫu](../.github/rulesets/develop-main.json) ở Settings → Rules →
Rulesets → Import ruleset để bắt buộc PR, một người duyệt và check `ci-gate`
trên `develop` và `main`.

Workflow `Performance baseline` chạy k6 trên stack Compose tạm khi bấm chạy
thủ công hoặc khi PR đổi `tests/performance/`. Tiêu chí là 100% check và lỗi
HTTP dưới 1%. Nhóm chưa chốt SLA nên p95 chỉ được ghi lại. Kết quả nằm trong
artifact `performance-*`.

Chưa có CD tự động hay staging riêng. Trước khi tự động hóa, chốt staging và
credential rồi làm theo [quy trình phát hành](../deploy/vps/README.md#quy-trình-phát-hành).

## Kết quả kiểm tra tại máy ngày 06/11/2026 (đóng Ticket A)

- Ruff backend: đạt (`All checks passed!`).
- Pytest toàn backend (`pytest tests -q`): **791 passed**.
- Flutter analyze: đạt (`No issues found!`); Flutter unit/widget: **182 passed**.
- Java E2E trên PostgreSQL 17 thật (migration Supabase đã apply): **68/68 passed**,
  trong đó `BudgetPlanIT` 11/11 — tạo kế hoạch, version cũ → 409, rebalance tăng
  `plan_version`, idempotency key trả lại kết quả đã lưu, thiếu key → 422, mua
  không có ví → 422, RLS chặn đọc dữ liệu của user khác.
- SonarCloud quality gate của PR #97: **OK** — security rating 1, reliability 1,
  maintainability 1, duplication 0.28%, hotspot review 100%.

## Kết quả kiểm tra tại máy ngày 08/11/2026 (lô câu hỏi trong một lượt)

- Ruff backend: đạt (`All checks passed!`).
- Pytest toàn backend (`pytest tests -q`): **807 passed**.
- Flutter analyze: đạt (`No issues found!`); Flutter unit/widget: **192 passed**.
- Lô câu hỏi: `ask_user_question` mang `questions[]` (tối đa 5 câu), mỗi câu
  có `multi_select`, mỗi lựa chọn có `exclusive` và `ratio` + `base_amount`.
  Server nhân ra tiền (500k × 40/50/60% → 200.000đ / 250.000đ / 300.000đ), model
  không tự tính. Tool mới `sum_amounts` cộng các khoản đã chọn.
- Client: mỗi câu một nhóm chips, một nút "Gửi câu trả lời" gửi cả lô trong một
  tin nhắn đánh số; câu đã trả lời hiện chỉ chip đã chọn.
- Schema lồng (`$defs`/`$ref`) được inline trước khi gửi Gemini; test build
  `types.Tool(function_declarations=...)` để chắc chắn API chấp nhận.
- **Kiểm bằng provider thật** (Gemini `gemini-2.5-flash`): lượt đầu model gọi
  `ask_user_question` với **2 câu** trong một lô (`multi_select=true` cho câu chi
  phí cố định, `exclusive=true` cho "Không có khoản cố định nào"); lượt sau, sau
  khi user trả lời, model hỏi tiếp **3 câu con** ("Ăn uống hết bao nhiêu tiền?",
  "Xăng xe hết bao nhiêu tiền?", "Bạn muốn tiết kiệm bao nhiêu?") với `ratio` +
  `base_amount=500000` → server tính ra 200.000đ / 250.000đ / 300.000đ.
- Hai lỗi phát hiện nhờ provider thật, đã sửa: `ratio=0` bị validator chặn
  (giờ cho phép, "không tiết kiệm" = 0 đồng); model tự thêm số thứ tự vào câu
  hỏi (giờ server bỏ số, client tự đánh số).

## Kết quả kiểm tra tại máy ngày 08/11/2026 (lần 2 — model gửi quá lựa chọn)

Báo cáo lỗi từ người dùng trên bản chạy thật: màn hình chỉ hiện dòng lỗi
`questions.1.options: List should have at most 4 items after validation, not 5`
và **không có câu hỏi nào**.

- Nguyên nhân: model đếm sai và gửi 6 lựa chọn cho một câu; validator
  `max_length=4` bác lô câu hỏi **toàn bộ**.
- Sửa: `MAX_QUESTION_OPTIONS` = 5; validator **cắt bớt** thay vì bác (giữ
  lựa chọn `exclusive` nếu nó nằm ngoài phần bị cắt); câu hỏi chỉ có 1 lựa chọn
  bị loại khỏi lô, phần còn lại vẫn tới người dùng; client bỏ lựa chọn "Khác"
  do model tự viết (client đã có sẵn "Khác" mở ô nhập tự do).
- Prompt (`finance-assistant-v3`) và tool description nói rõ "tối đa 5 lựa
  chọn" và "đừng tự thêm lựa chọn Khác".
- Ruff backend: đạt (`All checks passed!`).
- Pytest toàn backend (`pytest tests -q`): **814 passed** (thêm 7 test cho lô
  câu hỏi quá lựa chọn).
- Flutter analyze: đạt (`No issues found!`); Flutter unit/widget: **193 passed**
  (thêm test chip "Khác" của model không bị trùng).

## Kết quả kiểm tra tại máy ngày 17/10/2026

- Ruff backend: đạt; pytest API + unit: **66 passed**.
- Flutter analyze: đạt; Flutter unit/widget: **85 passed**.
- Android debug APK: build local thành công; máy có model ASR cục bộ, khác checkout CI không có model. Chưa chạy APK trên thiết bị trong lần rà soát này.
- Java: Maven `test-compile` đạt cho toàn bộ 6 source files, target Java 21; chưa thực thi integration. Hai workflow thay đổi đã qua `actionlint` 1.7.7.
- Compose: `config --quiet` đạt với giá trị giả chỉ dùng kiểm tra cấu hình; collection JSON, 29 script JavaScript và YAML mới đã kiểm tra cú pháp. Postman CLI 1.75.0 đã xác nhận đọc collection/xuất JUnit và trả mã lỗi khi không có API; đây không phải kết quả regression nghiệp vụ đạt.
- Pytest toàn backend: chưa thu thập được toàn bộ do môi trường local thiếu `lightgbm`.
- Docker daemon chưa hoạt động: chưa chạy Java/Postman với stack thật hoặc xác nhận workflow trên GitHub. Bộ mới cần kết quả Actions trước khi coi là đã nghiệm thu integration.
