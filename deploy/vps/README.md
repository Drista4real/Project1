# Kakeibo trên VPS

Chạy lệnh từ `~/kakeibo` trên VPS. Docker Compose ghép `compose.yaml` với
`compose.override.yaml` trong thư mục này. Mã nguồn nằm ở `~/kakeibo/repo`.
Các tệp trong Git là bản mẫu. Lệnh `git pull` trong `repo` sẽ không thay đổi
cấu hình đang dùng ở thư mục cha.

API dùng Docker target `local-ai`, một tiến trình Uvicorn, hai luồng PyTorch
trên CPU và tối đa 2 GiB RAM. PhoBERT và LoRA được gắn chỉ đọc tại `/weights`.
Gemini hỗ trợ phân loại dự phòng, Qwen đọc hóa đơn qua FPT Cloud. PhoWhisper
phiên âm trên Android. Worker Celery dùng image gọn và kết nối Redis nội bộ.

## Dựng máy mới

Cần Docker Engine, Docker Compose v2 trở lên và Git. Trỏ tên miền về VPS,
cho phép Caddy nhận lưu lượng trên cổng 80 và 443. API chỉ mở cổng 8000 trên
loopback của VPS. Cấu hình đã chạy trên máy 4 vCPU, 4 GiB RAM.

```bash
mkdir -p ~/kakeibo
cd ~/kakeibo
git clone -b develop https://github.com/Drista4real/Project1.git repo
cp repo/deploy/vps/compose.yaml repo/deploy/vps/compose.override.yaml repo/deploy/vps/Caddyfile .
install -m 600 repo/deploy/vps/.env.example .env
```

Các lệnh trên dành cho máy mới. Trên máy đang chạy, giữ `.env` hiện có.
Nếu chuyển từ cấu hình ghi trực tiếp phiên bản trong Compose, bổ sung hai
biến `API_TAG` và `WEIGHTS_RELEASE` vào `.env` trước khi áp dụng bản mẫu.

- Đổi tên miền trong `Caddyfile` nếu dùng địa chỉ khác.
- Điền `SUPABASE_URL` và `SUPABASE_PUBLISHABLE_KEY` của cùng dự án với Flutter.
  Điền `GEMINI_API_KEY` và `FPT_API_KEY` cho các dịch vụ tương ứng. Giữ
  `.env`, trọng số và bản sao lưu riêng ngoài Git.
- Đặt `API_TAG` riêng cho từng image mới. Ví dụ, dùng
  `echo "ai-$(git -C repo rev-parse --short HEAD)"` trong shell để tạo nhãn rồi ghi
  giá trị đã tính vào `.env`. `WEIGHTS_RELEASE` chọn thư mục trọng số độc lập.
  Các giá trị mẫu tương ứng bản triển khai ngày 13/12/2026.

## Chuẩn bị Model 1

Trên máy có bộ LoRA đã huấn luyện, làm theo [hướng dẫn Model 1](../../backend/app/infrastructure/ai/classifier/README.md)
để tải đúng phiên bản PhoBERT và thử suy luận offline. Lệnh chuẩn bị chỉ tải
model nền. Cần lấy bộ LoRA từ bản sao lưu hoặc lần huấn luyện đã kiểm chứng.

Chép qua SSH hai thư mục dưới đây từ máy chuẩn bị vào
`~/kakeibo/releases/<WEIGHTS_RELEASE>/weights/`, giữ đúng đường dẫn tương đối.

| Thư mục | Tệp dùng cho suy luận |
| --- | --- |
| `checkpoints/classifier_lora/` | `lora_config.json`, `adapter_config.json`, `adapter_model.safetensors`, `tokenizer_config.json`, `special_tokens_map.json`, `added_tokens.json`, `vocab.txt`, `bpe.codes` |
| `cache/phobert-lora/models--vinai--phobert-base-v2/snapshots/<base_revision>/` | `config.json` và `pytorch_model.bin` của phiên bản trong `lora_config.json` |

Nếu snapshot chứa liên kết tượng trưng, chép nội dung tệp đích hoặc giữ cả
thư mục `blobs` tương ứng. So khớp SHA-256 với bản gốc. Đảm bảo tài khoản
`app` trong container đọc được các tệp. Compose từ chối tự tạo thư mục model
bị thiếu. Khi đổi trọng số, tạo thư mục phiên bản mới để có thể quay lại.

## Khởi động và kiểm tra

```bash
cd ~/kakeibo
docker compose config -q
docker compose build api worker
docker compose up -d --wait --wait-timeout 150
docker compose ps
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/ready/ai
curl -fsS https://kakeibozen.duckdns.org/ready/ai
```

Thay tên miền khi kiểm tra máy khác. `/health` trả `ok` khi API hoạt động.
`/ready/ai` cần trả HTTP 200 với `status=ready` sau khi nạp Model 1. Nếu trả
503, kiểm tra `docker compose logs --tail 100 api`, phiên bản model, quyền
đọc và giới hạn bộ nhớ. Tránh chia sẻ log chứa dữ liệu riêng tư.

Flutter mặc định gọi `https://kakeibozen.duckdns.org`. Chạy từ `frontend/` trên máy phát triển.
Thay `emulator-5554` bằng mã thiết bị trong `flutter devices`.

```bash
flutter run -d emulator-5554
```

Nếu đổi tên miền, truyền `--dart-define=API_BASE_URL=https://<tên-miền-mới>`
khi chạy hoặc build lại APK. URL gốc không chứa `/api/v1`.

## Quy trình phát hành

Merge vào `develop` không tự cập nhật VPS. Mỗi lần phát hành đi theo sơ đồ
dưới đây và để lại một dòng trong `releases/deploy.log`.

```mermaid
flowchart LR
  PR[PR vào develop] --> Gate{ci-gate đạt?}
  Gate -- Không --> Fix[Sửa trên nhánh rồi chạy lại CI]
  Gate -- Có --> Review[Người khác duyệt PR] --> Merge[Merge vào develop]
  Merge --> Pick[Chủ repo chốt SHA phát hành]
  Pick --> Deploy[Sao lưu và cập nhật API]
  Deploy --> Check{/health và /ready/ai đạt?}
  Check -- Có --> Log[Ghi deploy.log]
  Check -- Không --> Back[Khôi phục bản cũ] --> Log
```

| Bước | Người làm | Điều kiện |
| --- | --- | --- |
| Duyệt PR | Một thành viên khác người viết | Check `ci-gate` đạt. Ruleset mẫu ở [.github/rulesets/develop-main.json](../../.github/rulesets/develop-main.json) |
| Chốt SHA | Chủ repo | Commit đã nằm trên `develop`, mọi check của commit đều xanh |
| Triển khai | Người có quyền SSH | Làm theo mục cập nhật bên dưới, ghi SHA trước và sau |
| Kiểm tra sau phát hành | Người triển khai, chủ repo xác nhận | `/health` trả 200 với `status=ok`. `/ready/ai` trả 200 với `status=ready`. `docker compose ps` không có dịch vụ lỗi. Log API 5 phút đầu không có lỗi 5xx mới. Đăng nhập app và mở Sổ thu chi |
| Quay lui | Người triển khai | Một kiểm tra ở trên trượt sau thời gian chờ 150 giây |

Không phát hành khi commit chưa xanh, khi đang trong đợt kiểm thử đã đóng
băng phiên bản, khi migration Supabase chưa được kiểm tương thích hoặc khi
chưa có bản sao lưu. Sau khi kiểm tra hoặc quay lui, ghi kết quả:

```bash
echo "$(date -u +%FT%TZ) after=$after result=<ok|rollback> by=<người làm> approved=<chủ repo>" >> releases/deploy.log
```

## Cập nhật riêng API và khôi phục

Trước khi cập nhật, giữ image đang chạy, bộ trọng số cũ và bản sao riêng
của hai tệp Compose cùng `.env`. Ghi lại tên thư mục sao lưu. Đặt `after`
bằng SHA đầy đủ đã được duyệt ở [quy trình phát hành](#quy-trình-phát-hành),
không lấy đầu nhánh lúc chạy lệnh.

```bash
cd ~/kakeibo
backup="releases/backup-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -m 700 "$backup"
cp -p compose.yaml compose.override.yaml .env "$backup/"
echo "$backup"
before=$(git -C repo rev-parse HEAD)
read -r -p "SHA đã duyệt: " after
git -C repo fetch origin develop
git -C repo merge-base --is-ancestor "$after" origin/develop
git -C repo merge --ff-only "$after"
echo "before=$before after=$after backup=$backup" | tee -a releases/deploy.log
```

Dừng nếu `merge-base` hoặc `merge --ff-only` báo lỗi: SHA chưa nằm trên
`develop` hoặc máy đang có thay đổi riêng.

So sánh bản mẫu mới với cấu hình hiện tại, áp dụng các thay đổi cần thiết
và đặt `API_TAG` mới trong `.env`. Giữ `WEIGHTS_RELEASE` nếu chỉ đổi mã API.

```bash
docker compose config -q
docker compose build api
docker compose up -d --no-deps --no-build --pull never --wait --wait-timeout 150 api
curl -fsS http://127.0.0.1:8000/ready/ai
```

Nếu phiên bản mới không sẵn sàng, khôi phục từ thư mục đã ghi ở trên.
Đặt lại biến `backup` nếu đã đổi phiên SSH. Lệnh sau dùng image cũ còn trên máy.

```bash
cd ~/kakeibo
cp -p "${backup:?}/compose.yaml" "$backup/compose.override.yaml" "$backup/.env" .
docker compose config -q
docker compose up -d --no-deps --no-build --pull never --wait --wait-timeout 150 api
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/ready/ai
```
