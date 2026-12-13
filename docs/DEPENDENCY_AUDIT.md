# Rà soát dependency, database và Git

[Issue #142](https://github.com/Drista4real/Project1/issues/142) · 12/12/2026 · Mốc đối chiếu `42dd8bd`

## Database

Phạm vi gồm [schema khởi tạo](../frontend/supabase/schema.sql), [24 migration](../backend/supabase/migrations/), mã ứng dụng và test trong repo. Có 24 bảng và 3 view trong schema `public` theo các khai báo SQL. Đợt rà soát này giữ nguyên toàn bộ SQL. Chưa kiểm tra dữ liệu, quyền thực tế hoặc ứng dụng bên ngoài trên môi trường triển khai.

| Đối tượng | Kết quả đối chiếu |
| --- | --- |
| `public.notes` | Bảng thử kết nối. Chỉ thấy ba tham chiếu trong schema khi tạo bảng, bật RLS và tạo policy. Không tìm thấy mã đọc hoặc ghi bảng trong ứng dụng. |
| `saving_goals.notes`, `debts_loans.notes` | Hai cột nghiệp vụ được [API quản lý](../backend/app/domain/management.py) và biểu mẫu Flutter sử dụng. |
| `budget_plan_proposals` | Ứng dụng gọi RPC để tạo và xác nhận đề xuất qua [repository ngân sách](../backend/app/infrastructure/repositories/budget_plans.py). |
| Ba view chi tiêu | Không tìm thấy truy vấn trực tiếp trong ứng dụng. [Migration phân quyền](../backend/supabase/migrations/202611230002_secure_spending_views.sql) và [kiểm thử API](../tests/backend-e2e/src/test/java/vn/kakeibo/e2e/SpendingViewsIT.java) duy trì quyền đọc theo người dùng. |
| `rebalance_plan` | [ADR 0016](adr/0016-close-rebalance-plan-to-clients.md) giữ hàm và thu hồi quyền gọi từ client. |
| Dự báo, cảnh báo và tư vấn đã lưu | [ADR 0019](adr/0019-retire-cashflow-inference.md) yêu cầu giữ khả năng đọc lịch sử sau khi gỡ Model 2. |

**Cập nhật ngày 13/12/2026** — [Migration 202612130001](../backend/supabase/migrations/202612130001_client_privileges.sql) gỡ chính sách `notes_public_access` và thu hồi quyền của ứng dụng trên bảng thử kết nối. Dữ liệu được giữ nguyên. [Kiểm thử phân quyền](../tests/backend-e2e/sql/client_privileges_test.sql) kiểm tra cả quyền kế thừa và khả năng tách ví của hai người dùng khách.

## Package và Git

- **Flutter** — Bản build Web thử nghiệm khi bỏ `cupertino_icons` báo thiếu font `packages/cupertino_icons/CupertinoIcons`. Giữ gói và phiên bản đã khóa dù ứng dụng không import trực tiếp.
- **Streamlit** — [Cấu hình demo](../frontend/requirements-demo.txt) đã nạp `requirements-classifier.txt` qua [LoRA inference](../backend/requirements-lora-inference.txt). Bỏ dòng nạp trực tiếp bị lặp vẫn giữ đủ 17 ràng buộc phiên bản khác nhau.
- **Colab LoRA** — Notebook chỉ import `datasets` để in phiên bản. [Script huấn luyện](../backend/scripts/train_classifier_lora.py) đọc bộ dữ liệu đã kiểm tra và dùng PyTorch DataLoader. Gỡ yêu cầu cài thư viện và mục báo phiên bản tương ứng.
- **Git** — Gitlink `agent-skills` không có ánh xạ trong `.gitmodules`, khiến `git submodule status` báo lỗi. Gỡ liên kết khỏi chỉ mục và bỏ qua riêng thư mục này ở gốc repo. Các skill cục bộ và `frontend/skills-lock.json` được giữ nguyên.

## Tương thích cần theo dõi

Flutter cảnh báo sắp ngừng hỗ trợ Gradle 8.14, Android Gradle Plugin 8.11.1 và Kotlin 2.2.20. Bản APK debug vẫn build thành công. Bước kiểm tra thử WebAssembly báo hai vị trí chưa tương thích trong thư viện `image` 4.3.0. Đợt này giữ nguyên phiên bản công cụ Android và lockfile Flutter.
