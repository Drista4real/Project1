# Dữ liệu giả để thử app trên máy cá nhân

**Chạy app của nhóm?** Dùng [Kakeibo - Render](../../README.md).
Thư mục này chỉ phục vụ kiểm thử riêng với Supabase Local và dữ liệu mẫu.
Xem [hướng dẫn thiết lập demo](../../LOCAL_SETUP.md) nếu cần chạy thử độc lập.

## Mở demo Android bằng một lệnh trên Windows

Từ thư mục gốc của repo, chạy trong PowerShell:

```powershell
.\start-local.ps1 -Cloud
```

Lệnh này kiểm tra Docker Engine, gọi `docker desktop start` nếu cần, chạy
Supabase Local và FastAPI có PhoBERT + LoRA, bật Qwen và Gemini, rồi tìm
hoặc khởi động máy ảo `Kakeibo_API_35`. Sau khi Android khởi động, script
kiểm tra các cổng từ máy ảo và mở Flutter ở chế độ debug. Lệnh kết thúc
sau khi mở app. Docker và máy ảo tiếp tục chạy. Đăng nhập lần đầu bằng
tài khoản trong [runtime/login.json](runtime/login.json).

| Lệnh | Khi nào dùng |
| --- | --- |
| `.\start-local.ps1 -Cloud` | Demo đầy đủ với hai khóa trong `backend/.env`. Khi dùng app, các yêu cầu cloud có thể tính phí. |
| `.\start-local.ps1` | Chạy PhoBERT trên CPU, tắt Qwen và Gemini. |
| `.\start-local.ps1 -Light` | Chạy bản nhẹ khi chưa có tệp mô hình, không kiểm tra `/ready/ai`. |
| `.\start-local.ps1 -Avd Pixel_API_35 -Cloud` | Chọn máy ảo khác theo tên trong `flutter emulators`. |

Cần Docker Desktop, Python, Flutter, Android SDK và một máy ảo đã tạo.
Chuẩn bị [Model 1](#chạy-model-1-trong-container-fastapi) và
[cấu hình cloud](#bật-qwen-trên-fpt-cloud-và-gemini) cho chế độ tương ứng.
Nếu Docker Desktop chưa hỗ trợ lệnh `docker desktop start`, mở Docker Desktop
trước. Script đợi tối đa 3 phút cho Android khởi động và không tự chọn điện
thoại thật. Để dừng backend mà giữ dữ liệu, chạy `python dev/local/demo.py stop`.
Đóng máy ảo riêng khi dùng xong.

## Chạy thủ công và dùng hot reload

Từ thư mục gốc của repo, khi Docker Desktop đang chạy:

```powershell
python dev/local/demo.py start
.\dev\local\run-app.ps1
```

Script thứ hai chạy Flutter trên Chrome ở cổng 5173, trỏ cả API và Supabase Auth
vào local. Dùng email/mật khẩu trong [runtime/login.json](runtime/login.json)
để đăng nhập. Đăng nhập đúng tài khoản demo để thấy dữ liệu đã nạp. Cần khởi động
lại app bằng cấu hình này; hot reload không thay được các `dart-define`.
Dừng phiên `flutter run` cũ trước khi chạy script để giải phóng cổng 5173.

## Android Emulator trên Windows

Sau khi khởi động Docker Local, mở máy ảo nếu chưa chạy. Kiểm tra tên máy
ảo bằng `flutter emulators` và ID thiết bị sau khi Android khởi động bằng
`flutter devices`. Ví dụ trên máy có AVD `Kakeibo_API_35`:

```powershell
flutter emulators --launch Kakeibo_API_35
flutter devices
.\dev\local\check-android.ps1 -Device emulator-5554
.\dev\local\run-app.ps1 -Device emulator-5554
```

Thay `emulator-5554` bằng ID vừa tìm. Lệnh kiểm tra dùng ADB trên máy ảo
để gọi FastAPI tại `10.0.2.2:18000/health` và Supabase Auth tại
`10.0.2.2:18001/auth/v1/health`. Cả hai cần trả HTTP 200. Nếu đã chạy
`start --ai`, thêm `-Ai` vào lệnh kiểm tra để xác nhận `/ready/ai` trả
`ready`. Kiểm tra này không đăng nhập và không gọi AI cloud.

Đăng nhập bằng tài khoản trong `dev/local/runtime/login.json`. Có thể đóng
màn hình lập kế hoạch tháng mà không lưu. Mở **Sổ thu chi** và đối chiếu
số dư với `python -X utf8 dev/local/demo.py verify`. Nếu API trả 401 khi
chưa đăng nhập thì kết nối đã thông, nhưng yêu cầu cần phiên hợp lệ.
Nếu app vẫn gọi cổng 8000, dừng app và chạy lại bằng `run-app.ps1` để
nạp `flutter-android.json`. Giữ cổng Docker trên loopback.

Địa chỉ `10.0.2.2` chỉ dùng cho máy ảo Android. Windows desktop dùng
`-Device windows`.

### Kiểm thử giao dịch trên Android

Dùng tài khoản demo và chọn **Tháng này** trong **Sổ thu chi**. Ghi lại số dư,
tổng chi, ngân sách còn lại và số giao dịch từ `python -X utf8 dev/local/demo.py verify`.
Nếu bật cloud, nội dung cần phân loại dự phòng có thể dùng hạn mức Gemini.

1. Nhấn **+ → Nhập nhanh AI**, nhập `an trua zen 47k` và chọn **Xem giao dịch**.
   Kiểm tra khoản chi 47.000 ₫, danh mục, ngày và ví trên bản nháp. Chọn
   **Áp dụng thay đổi**. Số giao dịch trong sổ vẫn phải giữ nguyên.
2. Bỏ chọn **Nhớ danh mục cho lần sau** và chọn **Lưu 1 giao dịch**. Số giao
   dịch tăng một, số dư giảm 47.000 ₫, tổng chi tăng 47.000 ₫. Mở **Ngân sách**
   và so sánh số còn lại với dự báo trên bản nháp. Tổng thu không thay đổi.
3. Mở đúng dòng vừa tạo trong **Sổ thu chi**. Chọn **Sửa giao dịch**, thay số
   tiền bằng 52.000 ₫ và lưu. Số dư giảm thêm 5.000 ₫, không có dòng mới.
4. Chỉ xóa dòng thử vừa sửa và xác nhận. Chạy lại `verify` rồi đối chiếu với
   số liệu ban đầu. Tổng chi cạnh danh sách phải khớp tổng chi của tháng
   đang xem, không tính thu nhập hoặc chuyển ví.

Ứng dụng dùng số dư gộp và ghi giao dịch nhập nhanh vào ví chính. Trong bộ
mẫu, ví chính ban đầu có 0 ₫ nên số dư riêng của ví có thể âm khi thử chi.

## Dữ liệu ban đầu

| Nội dung | Dữ liệu |
| --- | --- |
| Ví mẫu | Tiền mặt 2 triệu có sẵn; ngân hàng nhận thu nhập 30 triệu; ví điện tử nhận thu nhập 10 triệu |
| Giao dịch | 2 khoản thu, 9 khoản chi, 1 chuyển ví; ngày nằm trong tháng tạo bộ mẫu |
| Thẻ | Du lịch, Gia đình, Công việc, Học tập, Bạn bè |
| Liên kết thẻ | 11 liên kết; có giao dịch nhiều thẻ và giao dịch chưa gắn thẻ |
| Ngân sách | Tổng tháng 15 triệu; 4 trụ cột và 5 hạn mức danh mục |
| Thu nhập tháng | 40.000.000 ₫ |
| Chi tiêu tháng | 3.205.000 ₫ |
| Tổng số dư | 38.795.000 ₫ (gồm 2 triệu có sẵn; chuyển ví không tạo thu/chi) |

Auth còn tạo ví mặc định 0 đồng. Các ví/danh mục/giao dịch mẫu có tiền tố `[Demo]`.
Đây là dữ liệu giả được ghi qua API thật và database local, không phải dữ liệu
cố định ghi đè lên màn hình. Không nạp lịch sử AI/dự báo hoặc gọi dịch vụ AI cloud.

## Thử thẻ và tìm kiếm

1. Vào **Cài đặt** → **Thẻ của bạn**. **Quản lý thẻ** tạo/sửa/xóa thẻ;
   **Gắn thẻ** chọn giao dịch và thẻ để tạo liên kết.
2. Nhập `#dulich`, `#du lich` hoặc `#Du lịch` vào ô tìm kiếm. Cả ba cách đều khớp
   thẻ **Du lịch**, chỉ trả về giao dịch thực sự đã gắn thẻ đó.
3. Ban đầu có 3 giao dịch mang thẻ Du lịch: khách sạn, vé máy bay và chuyển ví
   cho chuyến đi. Giao dịch thuốc có chữ “du lịch” trong ghi chú nhưng chưa gắn
   thẻ sẽ không xuất hiện với hashtag. Tìm thường `du lich` vẫn xét cả ghi chú.
4. Chọn thêm chip **Gia đình** khi đang tìm `#dulich`: chỉ vé máy bay khớp cả hai.
5. Gắn hoặc gỡ một thẻ, quay lại để tải dữ liệu và kiểm tra tìm kiếm/xuất báo cáo.
   Khoảng thời gian đang chọn cũng được áp dụng; dữ liệu mẫu thuộc tháng tạo mẫu.

## Chạy Model 1 trong container FastAPI

Dùng chế độ này để thử phân loại giao dịch tiếng Việt trên CPU. Chuẩn bị
[LoRA adapter và cache PhoBERT](../../backend/app/infrastructure/ai/classifier/README.md#setup-after-cloning)
theo đúng phiên bản trong `lora_config.json`. Docker gắn hai thư mục
`weights/checkpoints/classifier_lora/` và `weights/cache/phobert-lora/` ở chế độ
chỉ đọc. Giữ cả thư mục `blobs` lẫn `snapshots` trong cache.

```powershell
python -X utf8 dev/local/demo.py start --ai
python -X utf8 dev/local/demo.py verify --ai
```

Lần build đầu cần Internet để tải thư viện CPU. Khi chạy, Model 1 dùng tệp
trên máy. Lệnh `start --ai` đợi Docker kiểm tra `/health`, đăng nhập Supabase
Local, kiểm tra `/ready/ai` và gửi “ăn trưa 40k” đến `/api/v1/ingestion/text`.
Kết quả mong đợi là `LOCAL | Ăn uống | 40000 VND`. Bản nháp không được lưu.
Lệnh `verify --ai` chạy lại kiểm tra trên hệ thống đang hoạt động.

Nếu `/health` trả 200 nhưng `/ready/ai` trả 503, kiểm tra hai thư mục trên,
xem `docker logs project1-local-demo-api-1` rồi chạy lại `start --ai`.
Lệnh `start` không có `--ai` chuyển về bản nhẹ. Hai chế độ dùng chung dữ liệu
demo và cùng lệnh `stop`. Không cần `reset` khi đổi chế độ.

## Bật Qwen trên FPT Cloud và Gemini

Từ thư mục gốc, dùng `--ai --cloud` để chạy cả PhoBERT, đọc hóa đơn qua
FPT và phân loại dự phòng hoặc trò chuyện qua Gemini. Cần `python-dotenv`
trên máy chạy lệnh khởi động. Nếu thiếu, chạy `python -m pip install python-dotenv`.

```powershell
python -X utf8 dev/local/demo.py start --ai --cloud
python -X utf8 dev/local/demo.py verify --ai --cloud
```

- Chỉ `start --cloud` (có hoặc không có `--ai`) đọc cấu hình dịch vụ từ
  `backend/.env`. Cần cả `FPT_API_KEY` và `GEMINI_API_KEY`. Biến của tiến trình
  được ưu tiên, kể cả giá trị rỗng. Dùng giá trị trực tiếp, không dùng tham
  chiếu `${...}` trong tệp này. Chạy lại lệnh khởi động sau khi đổi khóa.
- `QWEN_BASE_URL` dùng `https://mkp-api.fptcloud.com/v1`. Có thể chọn model
  qua `QWEN_MODEL`, `GEMINI_MODEL` (chat), `GEMINI_INPUT_MODEL` (phân loại)
  và `GEMINI_FALLBACK_MODEL` (để trống để tắt model chat dự phòng).
- Hai lệnh trên kiểm tra Model 1 qua `/ready/ai` và khởi tạo hai bộ kết nối
  trong container API. Chúng bỏ qua bước gửi giao dịch thử để tránh gọi cloud
  ngoài ý muốn. Kết quả không xác nhận hiệu lực khóa, quyền dùng model hay hạn mức.
- Khi dùng app, ảnh hóa đơn, nội dung cần phân loại hoặc trò chuyện có thể
  được gửi tới nhà cung cấp và tính phí. Chạy lại `start --ai` để tắt cloud.
  `verify` chỉ kiểm tra, không đổi chế độ.
- Khóa được truyền qua biến môi trường của container API. Người có quyền
  quản lý Docker có thể đọc các biến này. Không chia sẻ đầu ra đầy đủ của
  `docker inspect` hay `docker compose config`. Không đưa khóa vào Flutter.

### Kiểm thử thật qua API và Supabase Local

Sau khi chạy `start --ai --cloud`, mở PowerShell tại thư mục gốc. Cần
`pytest` và `Pillow>=10.1` trên máy chạy kiểm thử. Lệnh sau **dùng hạn mức
và có thể phát sinh phí**. Chỉ định rõ tệp để chạy, vì pytest không tự thu
thập `live_ai.py` khi chạy cả thư mục.

```powershell
python -X utf8 -m pytest tests/dev/live_ai.py -v --durations=5
```

Thêm `-k gemini` hoặc `-k qwen` để chỉ thử một dịch vụ. Gemini phân loại
khoản thu giả từ thiết kế logo. Qwen đọc một hóa đơn cà phê 40.000 đồng
tạo trong bộ nhớ. Bài kiểm thử dùng tài khoản demo hiện có, không gửi
giao dịch thật hay thông tin đăng nhập tới nhà cung cấp. Không sửa giao
dịch trong lúc chạy vì bài kiểm thử so sánh tổng quan tài chính và danh
sách giao dịch trước và sau khi tạo bản nháp.

Bộ đầy đủ cũng kiểm tra `/health`, `/ready/ai`, phân loại qua PhoBERT
và phản hồi HTTP 401 khi thiếu phiên đăng nhập. Kết quả Gemini áp dụng
cho `GEMINI_INPUT_MODEL`. Model chat và hạn mức còn lại cần kiểm tra riêng.

## Quản lý local

```powershell
python dev/local/demo.py verify # Đọc lại tổng tiền và số lượng thẻ/liên kết
python dev/local/demo.py stop   # Dừng local, giữ dữ liệu
python dev/local/demo.py start  # Chạy lại, giữ các thay đổi và không seed trùng
python dev/local/demo.py reset  # Xóa RIÊNG database demo local
python dev/local/demo.py start  # Tạo lại bộ mẫu từ đầu sau reset
```

API: `http://localhost:18000`; Auth/PostgREST: `http://localhost:18001`;
Mailpit thử email: `http://localhost:18025`. Chỉ bind loopback. File cấu hình và
tài khoản sinh trong `runtime/` được Git bỏ qua. Supabase và dữ liệu mẫu luôn
dùng cấu hình local riêng, kể cả khi bật `--cloud`.
URL HTTP chỉ dùng cho cổng Docker bind loopback. Android emulator dùng alias
`10.0.2.2` để truy cập chính các cổng đó; đây không phải cấu hình LAN/production.
Khóa local giữ nguyên giữa các lần chạy; app/test account không bị đổi khi start.
Base schema chỉ chạy một lần. Migrations được theo dõi theo tên và checksum;
script dừng nếu sửa một migration đã áp dụng thay vì tự ghi đè cấu trúc cũ.

## Lỗi “dữ liệu không tồn tại” khi ghi nhận thu nhập ví

Migration cập nhật database; container API cũng cần được build lại. Với backend
ở cổng 8000, từ thư mục `backend`:

```powershell
docker compose up --detach --build --no-deps api
```

Kiểm tra `/openapi.json` có endpoint
`/api/v1/manage/accounts/{key}/initial-income`. Nếu thiếu endpoint này, 404 là
backend chưa cập nhật, không phải bằng chứng ví đã bị xóa. App phân biệt lỗi này
với trường hợp bản ghi thực sự không còn tồn tại. Sau khi cập nhật backend, tải
lại danh sách và mở ví hiện có để ghi nhận thu nhập; không cần xóa/tạo lại ví.
