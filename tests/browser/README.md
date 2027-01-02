# Selenium automation trên trình duyệt

Workflow: [Selenium web browsers](../../.github/workflows/selenium-web.yml).
Theo dõi tại [issue #22](https://github.com/Drista4real/Project1/issues/22).

Pipeline khởi đầu chạy **ứng dụng Flutter web đã compile thật** trên Chrome,
Edge và Firefox, không dùng mock UI. Phạm vi hiện tại là smoke UI/validation;
chưa xác nhận đăng nhập thành công, CRUD hoặc số dư với backend/database thật.

## D8 trên Chrome

[Workflow D8](../../.github/workflows/tv4-d8.yml) chạy 11 ca giao dịch trên mã
được checkout của PR hoặc bản push lên develop/main khi các đường dẫn liên quan
thay đổi. Mỗi ca dùng ví riêng trong Docker, đối chiếu API và SQL. Với số tiền
không hợp lệ, D8 chờ hai giây sau khi bấm Lưu, kiểm tra không có POST tạo giao
dịch và đối chiếu lại ví. Xem SHA, số POST và trạng thái ví trong record.json
của từng ca tương ứng trong artifact D8.

## Các pipeline/job

```text
push / pull_request / workflow_dispatch
  └─ build-web (Ubuntu 24.04, Flutter 3.47.7)
       └─ artifact web build duy nhất
            ├─ browser-smoke: chrome  (Windows Server 2022)
            ├─ browser-smoke: edge    (Windows Server 2022)
            └─ browser-smoke: firefox (Windows Server 2022)
                 └─ Selenium browser gate
```

- Build một lần, tất cả trình duyệt dùng cùng bundle. Python 3.12, pytest 9.1.1
  và Selenium 4.51.0 được ghim trong workflow/requirements.
- Runner Windows 2022 có Chrome, Edge và Firefox; Selenium Manager chọn driver
  khớp browser đang cài. Browser do runner cập nhật, phiên bản thực tế được ghi
  vào `browser.json`; không xem đây là môi trường browser cố định phiên bản.
- `fail-fast: false`: lỗi Chrome không hủy test Edge/Firefox. Không retry hay
  dùng `continue-on-error`; gate chỉ đạt khi build và mọi browser đều đạt.
- Chạy khi push lên `main` hoặc `develop`, hoặc khi mở hay cập nhật PR,
  nếu có thay đổi trong `frontend/**`, `tests/browser/**` hoặc chính workflow.
  Muốn chạy thủ công: **Actions → Selenium web browsers → Run workflow** sau
  khi workflow có trên default branch.
- Với PR thuộc phạm vi trên, `ci-gate` đợi kết quả **Selenium browser gate**.
  Mỗi trình duyệt lưu JUnit riêng. TC15 có đăng nhập là bộ chạy độc lập.
- [Đối chứng CI06 trên nhánh thử](https://github.com/Drista4real/Project1/actions/runs/49461703712)
  thêm một phép kiểm tra cố ý trượt trên Firefox sau 7 ca smoke. Chrome và
  Edge đạt 8/8, Firefox đạt 7/8, gate báo lỗi. Không gộp ca gây lỗi vào bộ
  smoke. Lượt chạy bình thường vẫn có 7 ca trên mỗi trình duyệt.

## TC15 trên Chrome với tài khoản thử

Workflow [TV4 TC15 Chrome](../../.github/workflows/tv4-tc15.yml) chạy độc lập với
7 ca smoke. Khi thay đổi TC15, cấu hình dùng chung hoặc chính workflow,
PR phải qua cả job `tc15` theo bộ lọc đường dẫn. Trên `develop` và `main`,
GitHub cũng chạy lại khi gộp các thay đổi đó.

Khi đổi `tests/browser/requirements.txt`, chạy lại lệnh ở đầu
[`tc15/requirements.lock`](tc15/requirements.lock) từ thư mục gốc.
CI đối chiếu phiên bản với bộ smoke và chỉ cài wheel đã khớp SHA-256
cho Python 3.12 trên Linux.

Mỗi lượt dùng một tài khoản mới, một ví mới và một phiên Chrome mới.
Auth, PostgreSQL và FastAPI chạy trong project Compose riêng của job.
Kiểm tra số dư ban đầu 100.000 đ, chi 60.000 đ, tải lại vẫn còn 40.000 đ,
xóa giao dịch và tải lại để xác nhận ví trở về 100.000 đ. Không dùng VPS.

Mở artifact `tc15-chrome` của lượt chạy để xem `junit.xml`, `browser.json`,
hai tệp `state.log`, tám ảnh và `summary.json`. Trên PR, `head_sha` là commit
nhánh nguồn và `sha` là bản GitHub ghép thử với nhánh đích. Trên push hai mã
trùng nhau. Nếu test trượt, chỉ lưu trạng thái ví và thông tin trình duyệt
đã có. CI dọn container, volume và cấu hình dùng một lần khi kết thúc.

## Kịch bản smoke hiện tại

1. Flutter render màn hình đăng nhập và nút tiếp tục bằng khách khi chưa có phiên.
2. Mở/refresh route Cài đặt khi chưa có phiên vẫn yêu cầu đăng nhập.
3. Gửi form đăng nhập rỗng hiển thị validation email/password.
4. Nhập email sai và password rỗng bị chặn ở UI.
5. Chuyển đăng nhập ↔ đăng ký và validation form đăng ký.
6. Chọn đăng nhập bằng OTP. Email rỗng bị chặn trước khi gửi mã.
7. Chọn khôi phục mật khẩu. Email rỗng bị chặn trước khi gửi mã.

Mỗi test tạo browser/profile mới. Selenium dùng explicit wait thay cho sleep
cố định, thao tác click/gõ qua WebDriver; không truy cập Dart state hoặc gọi
thẳng callback nghiệp vụ bằng JavaScript.

## Build kiểm thử và cấu hình

`build_web.py` build entry point thật `lib/main.dart` với:

| Define | Giá trị |
| --- | --- |
| `SUPABASE_URL` | `http://127.0.0.1:1` |
| `SUPABASE_ANON_KEY` | `sb_publishable_browser_smoke_only` |
| `API_BASE_URL` | `http://127.0.0.1:1` |
| `ENABLE_WEB_SEMANTICS` | `true` |

Các địa chỉ này cố ý không có service: test chỉ dùng form không hợp lệ, không
đăng nhập/ghi dữ liệu thật và không cần GitHub Secrets. `SupabaseConfig` đọc
`--dart-define`; khi build app bình thường không truyền define thì giữ cấu hình
mặc định hiện có. Không sử dụng service-role key trong frontend.

Flutter render canvas; build kiểm thử bật `SemanticsBinding.ensureSemantics()`
để có accessibility DOM. Các phần tử quan trọng có `Semantics.identifier` và
Selenium tìm `flt-semantics-identifier` qua shadow DOM. Không dùng Dart `Key`
như HTML ID. Các identifier được dùng chung với UI thật, không có màn fake.

`--no-web-resources-cdn` đóng gói CanvasKit cục bộ. Model ASR được sinh cục bộ
không có trong checkout CI; browser smoke không kiểm tra voice trên Android.
Bundle có marker `browser-test-config.json`; runner từ chối bundle không do
script build tạo hoặc cấu hình không khớp. Đây là kiểm tra nhầm cấu hình,
không phải cơ chế sandbox cho code không tin cậy.

## Chạy local trên PowerShell

Để khớp [workflow Selenium](../../.github/workflows/selenium-web.yml), dùng
Flutter **3.47.7**, Python **3.12** và trình duyệt cần thử. Nếu script A8
báo thiếu Flutter, kiểm tra PATH và đối chiếu `flutter --version` với workflow.
Bộ smoke không cần Docker. TC15 dùng dịch vụ riêng như mô tả ở trên.

Để giữ log cũ, dùng [bản sao thử A8](../../README.md#kiểm-thử-a8-trên-windows).
Khi chạy trực tiếp từ gốc một bản sao sạch, chỉ tạo môi trường lần đầu.
Nếu đã có Python Launcher và Python 3.12, có thể dùng
`py -3.12 -m venv .venv-browser-a8` thay cho lệnh `uv`.

```powershell
flutter --version
uv venv --python 3.12 --seed .venv-browser-a8
$webPy = (Resolve-Path .\.venv-browser-a8\Scripts\python.exe).Path
& $webPy --version
& $webPy -m pip install -r tests/browser/requirements.txt
Push-Location frontend
flutter pub get --enforce-lockfile
Pop-Location
& $webPy tests/browser/build_web.py
if ($LASTEXITCODE) { throw 'Build web chưa đạt' }
& $webPy tests/browser/run.py --browser chrome
& $webPy tests/browser/run.py --browser edge
& $webPy tests/browser/run.py --browser firefox
```

Thêm `--headed` để quan sát browser. Runner tự mở static server ở cổng trống,
chỉ bind `127.0.0.1`; luôn dừng server khi pytest kết thúc và trả đúng exit code.
Không chạy `pytest` từ root dùng config của backend/ML; `run.py` chọn riêng
`tests/browser/pytest.ini`. Selenium Manager cần mạng ở lần đầu để tải driver;
nếu máy không có Firefox thì cài Firefox trước hoặc để Manager tải browser
trong cache. Không cần tắt kiểm tra TLS để chạy test.

## Báo cáo và xử lý lỗi

Artifact Actions: `selenium-<browser>-<run_id>-<attempt>`, giữ 7 ngày:

- `junit.xml`: kết quả pytest, gồm lỗi setup/driver và lỗi assertion.
- `browser.json`: browser, phiên bản driver và nền tảng thực tế.
- `server.log`: request tới web bundle.
- Khi lỗi có browser session: PNG, HTML và console log nếu driver hỗ trợ;
  Firefox có thể không hỗ trợ `get_log`, khi đó có file ghi lý do thiếu evidence.

Local ghi trong `tests/browser/artifacts/<browser>/` (gitignore). Build artifact
giữ 3 ngày, chỉ dùng debug CI và không phát hành thành bản người dùng.
Không upload session/token hay dùng profile Chrome cá nhân trong các test mới.

Nếu không thấy semantics, kiểm tra đã build bằng `build_web.py`, build có
`ENABLE_WEB_SEMANTICS=true` và đã đợi app khởi động. Nếu driver không khởi động,
xem lỗi Selenium Manager, version thực tế, quyền chạy browser và truy cập mạng
tới vendor; lỗi setup phải giữ CI thất bại.

Test reload phải đợi cả URL `/settings` và tiêu đề riêng của màn Cài đặt trước
khi refresh, rồi kiểm tra lại cả hai sau refresh. Click WebDriver có thể kết thúc
trước khi Flutter cập nhật browser history; chỉ tìm `nav-settings` chưa đủ vì
nút này xuất hiện ở mọi màn. Regression này được theo dõi tại
[issue #24](https://github.com/Drista4real/Project1/issues/24).

## Mở rộng sau pipeline nền

Thêm các file `test_*.py` trong `scenarios/` và dùng fixture `browser` để có
cleanup/evidence. Giữ selector trong helper/page object khi số màn tăng lên.
Không đưa case CRUD thật vào suite này với endpoint cổng 1. Bước tiếp theo là
job riêng có Auth/API/database thử nghiệm, user ngẫu nhiên và teardown dữ liệu,
rồi test đăng nhập → nhập/review → lưu → ví/báo cáo → sửa/xóa → logout. OAuth,
camera/microphone, offline sync, performance và Safari cần môi trường/job riêng.

Tài liệu chính thức: [Flutter web accessibility](https://docs.flutter.dev/ui/accessibility/web-accessibility),
[Selenium Manager](https://www.selenium.dev/documentation/selenium_manager/),
[Windows 2022 runner image](https://github.com/actions/runner-images/blob/main/images/windows/Windows2022-Readme.md).

## Kết quả local ngày 17/10/2026

| Browser trên Windows | Kết quả |
| --- | --- |
| Chrome 155.0.8059.84 | 5/5 đạt |
| Edge 155.0.4283.45 | 5/5 đạt |
| Firefox 158.0 | 5/5 đạt |

Đã kiểm tra build Flutter web release, `flutter analyze`, Ruff và `actionlint`.
85 Flutter unit/widget test đạt; sau chỉnh ranh giới semantics đã chạy lại 8 test
app/ledger/transaction liên quan và đều đạt. Local dùng Python 3.13.7; workflow
ghim Python 3.12. Đây là kết quả local khi dựng pipeline; xem kết quả Actions
tương ứng từng commit để xác nhận pipeline trên runner GitHub.
