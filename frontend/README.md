# Flutter ↔ FastAPI

Đăng nhập/đăng ký, OTP email, quên mật khẩu và khách liên kết email được mô tả
trong [hướng dẫn cấu hình Supabase Auth](supabase/README.md). Cần cấu hình SMTP,
mẫu thư OTP và Anonymous Sign-Ins trên Supabase để sử dụng dịch vụ thực.

Logo gốc và preview Android nằm trong `assets/branding/`; tái tạo PNG và native
resources bằng `python tool/generate_branding.py` (cần Pillow).

Bản v1 phát hành Android APK, backend Docker trên VPS. Xem
[hướng dẫn phát hành](../docs/release-v1.md) để tạo khóa ký và build APK với URL API thật.

Ứng dụng dùng Supabase Auth để đăng nhập và chuyển access token của người dùng
qua header `Authorization: Bearer ...` khi gọi FastAPI. Dữ liệu tài chính được
đọc/ghi qua backend; không cần và không được đưa service role key vào Flutter.

## Cấu trúc mã Flutter

Các màn hình được tổ chức theo chức năng, với `screens/` cho màn hình và
`widgets/` cho thành phần riêng của chức năng đó:

```text
lib/
├── main.dart                  # Khởi tạo Supabase và chạy ứng dụng
├── app/                       # Widget ứng dụng, router, dependencies, thanh điều hướng
│   ├── kakeibo_app.dart
│   ├── app_router.dart
│   ├── app_routes.dart
│   ├── app_dependencies.dart
│   └── widgets/
├── core/                      # Cấu hình, HTTP client, theme
│   ├── config/supabase_config.dart
│   ├── network/
│   └── theme/
├── features/
│   ├── auth/screens/          # Đăng nhập, đăng ký
│   ├── ledger/                # Sổ thu chi: screens/, widgets/
│   ├── transactions/screens/  # Thêm, sửa, xem chi tiết giao dịch
│   ├── budget/                # Ngân sách: screens/, widgets/
│   ├── reports/               # Báo cáo: screens/, widgets/
│   ├── forecast/              # Dự báo: screens/, widgets/
│   ├── ai/                    # Nhập nhanh, tư vấn: screens/, widgets/
│   ├── settings/screens/      # Hồ sơ, tìm kiếm, tùy chọn
│   ├── management/            # CRUD dùng chung cho các phân hệ tài chính
│   │   ├── open_finance_module.dart
│   │   ├── config/management_metadata.dart
│   │   ├── screens/           # Chọn phân hệ, danh sách, form nhập liệu
│   │   └── widgets/
│   └── finance/               # Dữ liệu và nghiệp vụ dùng bởi các màn tài chính
│       ├── data/              # Datasources, models, repository implementations
│       └── domain/            # Entities, repository contracts, usecases
└── shared/
    ├── widgets/               # Card, progress, form, trạng thái tải dữ liệu
    └── formatters/            # Định dạng tiền

test/
├── app/
├── core/network/
├── features/                  # finance/, ledger/, management/, settings/, transactions/
└── helpers/                   # Repository giả lập và thiết lập Supabase cho kiểm thử
```

Khi thêm UI, đặt file vào chức năng tương ứng trong `features/`. Chỉ tạo
`widgets/` khi có thành phần riêng cần tách. Thành phần dùng ở nhiều chức năng
nằm trong `shared/`; cấu hình và hạ tầng nằm trong `core/`; khai báo route và
khởi tạo dependencies nằm trong `app/`. Dùng import `package:project_one/...`
cho mã trong `lib/` để dễ theo dõi phụ thuộc khi di chuyển file.

Màn sổ thu chi nằm tại `features/ledger/screens/ledger_screen.dart`.
`ledger_content.dart` là file `part` chứa bố cục của màn này và dùng chung state.
Form giao dịch nằm trong `features/transactions/screens/`; form CRUD các phân
hệ khác nằm trong `features/management/screens/record_form_screen.dart`.

## Quản lý trạng thái bằng BLoC / Cubit

Frontend sử dụng `flutter_bloc`. Cubit nằm trong `features/<chức năng>/cubit/`,
nhận repository hoặc service qua constructor và phát state cho UI. Luồng hiện
tại gọi phương thức trực tiếp nên dùng Cubit; có thể dùng `Bloc<Event, State>`
khi một chức năng cần xử lý nhiều loại sự kiện.

- **Sổ thu chi:** `LedgerCubit` quản lý số dư, giao dịch, tải/lỗi, lịch và tháng.
- **Báo cáo / ngân sách:** `ReportsCubit` quản lý kỳ, ngày và tab;
  `BudgetMonthCubit` quản lý tháng. `AsyncDataCubit<T>` tải dữ liệu qua
  `FinanceDataView<T>` dùng chung, với trạng thái initial/loading/success/failure.
- **Dự báo / cài đặt:** `ForecastCubit` quản lý số ngày và cập nhật cảnh báo;
  `SettingsCubit` tải hồ sơ, lưu tùy chọn và lọc giao dịch theo nội dung/thẻ/ngày.
- **Đăng nhập / giao dịch:** `AuthCubit`, `TransactionFormCubit` và
  `TransactionDetailCubit` quản lý request, kết quả và lỗi. UI xử lý điều hướng
  và thông báo qua `BlocConsumer`.
- **Quản lý / phong bao:** `ResourceListCubit` quản lý danh sách, phân trang và
  xóa; `RecordFormCubit` tải dữ liệu tham chiếu và lưu form;
  `CategoryEnvelopesCubit` quản lý tháng, tìm kiếm và thay đổi danh mục;
  `EnvelopeFormCubit` lưu danh mục/hạn mức và tái cân bằng phân bổ.

Widget giữ Cubit theo vòng đời màn hình, truyền bằng `bloc:` vào `BlocBuilder`
hoặc `BlocConsumer`, và gọi `close()` trong `dispose()`. Controller nhập liệu,
`FormState`, date picker và dialog thuộc UI. `setState` chỉ còn dùng cho lựa chọn
cục bộ trong form (màu, biểu tượng, xem trước tỷ lệ) và trạng thái mở form từ
màn nhập nhanh AI; tải/lưu dữ liệu nằm trong Cubit.

Các Cubit tải dữ liệu bỏ qua kết quả của request cũ khi đã có request mới hơn.
Các thao tác lưu/xóa chặn gửi trùng trong lúc chờ; kết quả async sau `close()`
không phát state. Khi bổ sung chức năng, đưa trạng thái nghiệp vụ vào Cubit
của chức năng và giữ các hiệu ứng điều hướng/thông báo ở UI.

Kiểm tra thay đổi bằng `flutter analyze` và `flutter test` từ thư mục `frontend`.

## Chạy Android với dịch vụ chung

Xem [hướng dẫn VS Code](../README.md) để chạy **Kakeibo - VPS**. Khi mở
riêng thư mục `frontend/`, chọn thiết bị Android, chạy `flutter pub get`
rồi `flutter run`. Không cần Docker hoặc file `.env` của backend.

Giá trị mặc định trong [BackendClient](lib/core/network/backend_client.dart)
trỏ tới `https://kakeibozen.duckdns.org`. [SupabaseConfig](lib/core/config/supabase_config.dart)
dùng Supabase Pro. Khi chuyển từ demo Docker, dừng phiên cũ và mở lại app
để Flutter nạp giá trị mặc định. Đăng nhập bằng tài khoản của app trên cloud.

Khi kiểm thử một backend khác, đặt rõ `API_BASE_URL` (URL gốc, không thêm
`/api/v1`), `SUPABASE_URL` và `SUPABASE_ANON_KEY` bằng `--dart-define`.
Backend và Flutter phải dùng cùng dự án Supabase thử nghiệm. Xem
[hướng dẫn demo cách ly](../LOCAL_SETUP.md) nếu cần dữ liệu mẫu.

## Các màn đã kết nối

- **Sổ thu chi:** tổng số dư và CRUD giao dịch, chọn ví/danh mục thật.
- **Ngân sách:** hạn mức theo tháng từ `/manage/budgets`; mức sử dụng được tính
  từ giao dịch chi tiêu thật. Sửa/tạo phong bao mở form CRUD và tải lại khi trở về.
  Ngân sách tổng được hiển thị riêng; các hạn mức danh mục/trụ cột có thể chồng
  lấn nên không được cộng vào nhau. Nếu trùng nhiều ngân sách tổng trong một
  tháng, bản ghi có ID mới nhất được dùng cho chỉ số tổng.
- **Báo cáo:** phân bổ danh mục và thu/chi theo tuần/tháng/năm được chọn, dùng
  ngày địa phương của thiết bị. Chuyển tiền giữa các ví không tính vào thu/chi.
- **Dự báo:** dữ liệu từ `/manage/cashflow_forecasts`, cảnh báo từ
  `/manage/cashflow_alerts` và tư vấn từ `/manage/ai_consultations`. Bộ lọc 7/14/30
  ngày có tác dụng; nếu nhiều dự báo cùng ngày thì dùng bản ghi có ID mới nhất.
  Các nút đã đọc/đã xử lý lưu trạng thái qua PATCH.
- **Cài đặt:** hồ sơ, giờ nhắc và tùy chọn được đọc/lưu qua `/manage/profile/me`.
  Thẻ, liên kết thẻ và giao dịch được lấy từ API để tìm theo nội dung/số tiền,
  thẻ và khoảng ngày. Các tùy chọn sinh trắc học/giao diện tối hiện được lưu vào
  hồ sơ; tích hợp khóa thiết bị và theme tối là chức năng riêng.
- **Quản lý tài chính:** CRUD toàn bộ phân hệ còn lại qua `/manage/...`.

Các lối vào quản lý được đặt theo ngữ cảnh: ví, danh mục, thu chi định kỳ và sổ nợ
ở **Sổ thu chi**; mục tiêu tiết kiệm ở **Ngân sách**; danh mục và thẻ ở **Cài đặt**.
Mục **Tất cả dữ liệu tài chính** trong Cài đặt vẫn mở toàn bộ phân hệ theo nhóm.
Trong danh sách, chạm một mục để chỉnh sửa/xem; menu của từng mục có sửa và xóa
với xác nhận. Form chia nhóm trường, có chọn màu/biểu tượng, chọn tháng ngân sách,
báo lỗi tại ô nhập và thanh lưu cố định phía trên bàn phím.

Các màn có trạng thái tải, lỗi/thử lại và dữ liệu rỗng; không dùng số liệu mẫu
khi API gặp lỗi. Kéo xuống để tải lại báo cáo, ngân sách và dự báo. Sau khi thêm
giao dịch qua nút điều hướng, màn hiện tại cũng tải lại.

Màn **Nhập Nhanh AI** nối ba cách nhập vào nháp giao dịch:

- **Xem giao dịch** gửi văn bản qua `/api/v1/ingestion/text` để Model 1 phân loại.
  Nội dung bản nháp được thêm dấu cho các cụm quen thuộc như “cat toc 100k”
  → “cắt tóc 100K”. Ô nhập giữ nguyên câu gốc.
- **Ghi âm** dùng PhoWhisper trên Android để phiên âm rồi gửi bản chép
  lời sang cùng API phân tích. Nếu phiên âm lỗi hoặc rỗng, app tự gửi bản ghi
  có tín hiệu đến API để phiên âm dự phòng. Gradle tự [chuẩn bị Model 3](../docs/MODEL3_SETUP.md)
  khi build Android.
- **Ảnh hóa đơn** cho phép chụp ảnh trên Android và iOS hoặc chọn ảnh có sẵn
  (JPEG/PNG/WebP tối đa 8 MB). Backend gọi Model 4 và trả một
  nháp theo tổng tiền VND, giữ ngày hóa đơn nếu đọc được. Ảnh được gửi đến dịch vụ
  AI. Nếu Qwen không đọc được tổng tiền hợp lệ, backend thử đọc ảnh bằng
  Gemini một lần. Khi xử lý tự động thất bại, chọn **Nhập thủ công**.

Mở nhập giao dịch qua dấu **+**; ô chat trên Trang chủ chỉ dành cho tin nhắn.
Khi AI trả một giao dịch, bảng **Kiểm tra giao dịch** tự mở; nếu có nhiều giao
dịch, màn hình cuộn đến danh sách nháp. Đóng bảng vẫn giữ nháp; **Áp dụng thay đổi**
chỉ sửa nháp, còn **Lưu giao dịch** mới ghi giao dịch. **Chuyển sang biểu mẫu**
mở form thủ công và giữ nội dung đã gõ.

Mọi cách nhập đều cho kiểm tra, sửa số tiền/ngày/danh mục trước khi xác nhận lưu;
không tự tạo giao dịch khi phân tích. Giả lập cần bật **Extended Controls →
Microphone → Virtual microphone uses host audio input** để nhận tiếng từ máy
tính. Chỉ bật quyền micro trong Android chưa bảo đảm giả lập có âm thanh đầu vào.
Chi tiết API và phạm vi fallback ở [ADR 0008](../docs/adr/0008-shared-ingestion-model-runtime.md).

Giao diện Nhập nhanh AI (#104) dùng một thanh tiêu đề, ô nội dung và hai nút
Ghi âm / Ảnh hóa đơn cùng kích thước. Nút Xem giao dịch nằm riêng bên dưới.
Màn nhập không có thanh tab để tránh mở thêm luồng nhập; nút Đóng trở về màn
trước. Các trạng thái xử lý dùng lời ngắn gọn; kết quả vẫn cần kiểm tra và lưu.
