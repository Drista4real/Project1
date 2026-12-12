---
type: d2-architect-index
feature: _shared
status: draft
updated: 2026-10-29
links:
  - GLOSSARY.md
  - docs/adr/0004-three-tier-ai-and-modality-fallback.md
  - docs/adr/0008-shared-ingestion-model-runtime.md
  - docs/adr/0019-retire-cashflow-inference.md
  - docs/SPECIFICATION.md
---

# Sơ đồ kiến trúc AI

> Hai sơ đồ ghi lại kiến trúc tháng 10/2026. Theo [ADR 0019](../../adr/0019-retire-cashflow-inference.md), Model 2 và Advisor trong hình đã được gỡ. Bảng dưới đây liệt kê các mô hình đang dùng.

| Sơ đồ | Các khối | Dịch vụ cloud | Cập nhật |
|---|---|---|---|
| [Thay đổi Model 1, 3 và 4](model-runtime-changes.svg) | So sánh trước–sau: classifier, luồng chữ/giọng nói, receipt adapter | Qwen được giữ nguyên; fallback không vẽ chi tiết | 2026-10-29 |
| [Kiến trúc AI 3 tầng](ai-three-tier.svg) | Thiết bị, backend CPU, cloud; phân bố Model 1–4 | Qwen inference, Gemini | 2026-10-19 |

![Kiến trúc AI 3 tầng và bốn phân hệ](ai-three-tier.svg)

[Ảnh PNG](ai-three-tier.png) · [Nguồn D2](ai-three-tier.d2)

Đây là hình minh họa kiến trúc mục tiêu theo [ADR 0004](../../adr/0004-three-tier-ai-and-modality-fallback.md), không phải đặc tả mới hay xác nhận toàn bộ kiến trúc đã được triển khai. Các quyết định và thuật ngữ tiếp tục lấy từ ADR và GLOSSARY gốc.

| Phân hệ | Vị trí | Trách nhiệm |
|---|---|---|
| Model 1 | Tầng 2 | PhoBERT + LightGBM phân loại văn bản; trích tiền theo quy tắc. |
| Model 3 | Tầng 1 | PhoWhisper phiên âm; transcript dùng được qua chuẩn hóa và Model 1. |
| Model 4 | Tầng 3 | Qwen đọc ảnh thành JSON và danh mục tổng hóa đơn; chỉ nhờ Model 1 khi danh mục còn mơ hồ. |

Các mũi tên biểu diễn trao đổi nghiệp vụ, không mô tả đầy đủ từng bước của giao thức. Kết quả AI phải qua kiểm định; bản nháp cần người dùng xác nhận trước khi lưu. Chỉ sau khi lưu thành công, dữ liệu mới phục vụ cập nhật dự báo.

Fallback được điều phối tự động theo tác vụ lỗi: text cho phân loại, audio gốc khi phiên âm lỗi, ảnh gốc khi đọc hóa đơn lỗi. Ngân sách mặc định là một yêu cầu Gemini fallback logic cho mỗi tác vụ nhập liệu. Transcript phục hồi vẫn qua classifier cục bộ. Đường media gộp trích xuất và danh mục chỉ bật sau đánh giá chất lượng; nếu chưa giải quyết được thì giữ bản nháp cần kiểm tra.

Render SVG và PNG bằng:

```powershell
node C:/Users/PC/.agents/skills/d2-activity/render.mjs docs/_shared/d2-architect/ai-three-tier.d2 --png
```
