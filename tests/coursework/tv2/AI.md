# Mô hình AI và nhập liệu bản nháp

Phần này trả lời bốn câu hỏi vấn đáp: model được huấn luyện thế nào, API xử lý model ra sao, Flutter gọi API ở đâu, đầu vào và đầu ra là gì. Mục cuối đối chiếu màn hình SR_005 với API44–46 (B6).

## Luồng tổng thể

Sơ đồ gốc ở `ai-pipeline.mmd`.

```mermaid
flowchart LR
  subgraph Train["Huấn luyện Model 1 (Colab T4)"]
    D["data/prepared<br/>train · validation · test"] --> P["underthesea<br/>tách từ"]
    P --> L["PhoBERT-base-v2 + LoRA<br/>r=8, alpha=16, 5 epoch"]
    L --> E["Chọn epoch theo<br/>Macro F1 validation"]
    E --> T["Đánh giá lại trên test"]
    T --> A["Adapter LoRA<br/>ngoài Git"]
  end

  subgraph App["Flutter"]
    U["Người dùng nhập<br/>chữ · giọng nói · ảnh"]
    V["PhoWhisper INT8<br/>sherpa-onnx trên máy"]
    R["Màn Kiểm tra giao dịch<br/>SR_005"]
  end

  subgraph API["FastAPI · chỉ trả bản nháp"]
    A44["API44 /ingestion/text"]
    A45["API45 /ingestion/audio"]
    A46["API46 /ingestion/receipt"]
    C{"Model 1<br/>tin cậy ≥ 0,8?"}
    G["Gemini gợi ý danh mục<br/>khi allow_cloud"]
    Q["Qwen VLM đọc hóa đơn"]
    GR["Gemini đọc lại hóa đơn"]
    GA["Gemini phiên âm"]
  end

  A -. tải khi khởi động .-> C
  U -- chữ --> A44
  U -- giọng nói --> V
  V -- nhận được lời --> A44
  V -- lỗi nhận dạng --> A45
  A45 --> GA
  GA -- văn bản, allow_cloud=false --> A44
  A45 -- im lặng hoặc lỗi: 422/503 --> M["Nhập thủ công"]
  A44 --> C
  C -- có --> DR["Bản nháp<br/>LOCAL"]
  C -- không --> G
  G --> DR2["Bản nháp<br/>GEMINI hoặc RULES"]
  U -- ảnh --> A46
  A46 --> Q
  Q -- đọc được --> DR3["Bản nháp QWEN"]
  Q -- lỗi --> GR
  GR -- đọc được --> DR4["Bản nháp GEMINI_IMAGE"]
  GR -- lỗi: 503 --> M
  DR --> R
  DR2 --> R
  DR3 --> R
  DR4 --> R
  R -- người dùng xác nhận --> S["API04 POST /transactions<br/>ghi sổ, trừ ví"]
```

## Model 1: phân loại danh mục chi tiêu

| Câu hỏi | Trả lời | Nguồn |
| --- | --- | --- |
| Dữ liệu | Bộ `data/prepared/expense_six_v2_defaults_20261015_annotations`, chia train, validation, test. Kiểm tra chống rò rỉ giữa các tập ở `tests/datasets`. | `docs/DATASET_PREPARATION_REPORT.md` |
| Tiền xử lý | Tách từ tiếng Việt bằng underthesea, cắt 128 token. | `app/infrastructure/ai/classifier/preprocessing.py` |
| Mô hình | PhoBERT-base-v2 gắn LoRA (r = 8, alpha = 16, dropout = 0,1). Chỉ huấn luyện adapter. | ADR 0020, `backend/scripts/train_classifier_lora.py` |
| Huấn luyện | 5 epoch, lr = 2e-4, batch 8 × 4 bước tích lũy, fp16 trên Colab T4, seed 42. | `TrainOptions` trong script |
| Chọn mô hình | Lấy epoch có Macro F1 cao nhất trên validation, nạp lại adapter rồi đánh giá trên test. | Script, dòng chọn `best_score` |
| Nhãn | 6 danh mục: Ăn uống, Đi lại, Mua sắm, Hóa đơn/Nhà ở, Y tế, Khác. | `classifier/config.py` |
| Lưu trữ | Adapter và cache base model nằm ngoài Git, cài theo README của classifier. | ADR 0020 |

Model 2 (dự báo dòng tiền) đã bỏ theo ADR 0019. Model 3 là PhoWhisper INT8 chạy offline trên Android qua sherpa-onnx. Model 4 là Qwen VLM đọc hóa đơn, Gemini làm dự phòng.

## API xử lý model

| API | Đầu vào | Xử lý | Đầu ra |
| --- | --- | --- | --- |
| API44 `POST /api/v1/ingestion/text` | JSON `text` 1–2000 ký tự, `allow_cloud`, danh mục của người dùng | Tách số tiền bằng quy tắc, không dùng model để tính tiền. Model 1 gán danh mục. Dưới ngưỡng 0,8 thì hỏi Gemini nếu `allow_cloud`, sau đó dùng quy tắc. | `drafts[]` gồm amount, transaction_type, category, confidence, source, warnings. Không có id. |
| API45 `POST /api/v1/ingestion/audio` | PCM16 mono 16 kHz, 0,25–20 giây | Chỉ dùng khi nhận dạng trên máy thất bại. Âm im lặng bị chặn trước khi gọi đám mây. | `{"text": ...}`. Flutter gửi tiếp văn bản tới API44 với `allow_cloud=false`. |
| API46 `POST /api/v1/ingestion/receipt` | Ảnh JPEG, PNG hoặc WebP, tối đa 8 MB và 20 megapixel | Qwen đọc trước. Lỗi thì Gemini đọc lại một lần và kiểm tra tổng in. | Một bản nháp theo tổng in, không tách từng món. Cả hai lỗi thì 503 không có bản nháp. |

Flutter gọi ba API này trong `frontend/lib/features/ai/data/ai_input_repository.dart` (`analyze`, `transcribe`, `analyzeReceipt`). Cả ba chỉ trả bản nháp. Giao dịch chỉ được ghi khi người dùng xác nhận trên màn Kiểm tra giao dịch, qua API04.

## Đối chiếu SR_005 với API44–46 (B6)

Collection API44–46 chạy trên stack cục bộ, Auth và nhà cung cấp AI là bản giả lập. Cột cuối ghi phần nào chỉ chứng minh được ở tầng khác.

| VP | Kỳ vọng ở SR_005 | Ca API đã chạy | Kết quả | Phần cần tầng khác |
| --- | --- | --- | --- | --- |
| VP05-01 | Chỉ có dấu cách thì không tạo bản nháp | API44-08 | 422, không có bản nháp | Nút bị vô hiệu là việc của Flutter (UI05-01) |
| VP05-02 | "ăn trưa 65k" ra một bản nháp 65.000 đ, sổ trống, ví 100.000 đ | TC12-API | 200, một bản nháp 65000, không có id | Sổ và ví thật: `IngestionIT` (TV3) |
| VP05-03 | Sửa còn 60.000 đ chỉ đổi bản nháp | Không thuộc API44 | Không áp dụng | Flutter và `IngestionIT` (TC13) |
| VP05-04 | Xác nhận tạo đúng một khoản, ví còn 40.000 đ | Không thuộc API44 | Không áp dụng | API04 và `IngestionIT` (TC13) |
| VP05-05 | Nhận dạng trên máy thành công thì không gọi API45 | API44 nhận văn bản | Không áp dụng ở API | Flutter (UI05-05) |
| VP05-06 | Nhận dạng lỗi: API45 trả văn bản, API44 nhận `allow_cloud=false` | API45-01, API45-05, TC12-API | 200, đếm đúng một lượt gọi nhà cung cấp mỗi bản ghi hợp lệ | pytest `test_recovered_text_uses_local_parser_only` chứng minh không gọi đám mây lần hai |
| VP05-07 | Bản ghi trống báo chưa nhận được lời nói, có nhập thủ công | TC19, API45-04 | 422, gợi ý nhập thủ công, 0 lượt gọi nhà cung cấp | Thông báo trên UI: Flutter (UI05-07) |
| VP05-08 | Hóa đơn nhiều món ra một bản nháp theo tổng in và ngày hóa đơn | API46-01, API46-02 | Một bản nháp 50.000 đ, ngày 2026-12-14, không tách 2 món | Ảnh thật cần model thật |
| VP05-09 | API46 lỗi 503 thì không có bản nháp và cho nhập thủ công | TC20 | 503, không có `drafts`, không lộ chi tiết nhà cung cấp | Nút nhập thủ công: Flutter (UI05-09) |
| VP05-10 | Hủy chọn ảnh giữ nguyên dữ liệu | Không gửi request | Không áp dụng | Flutter (UI05-10) |

503 có kiểm soát được kiểm ở ba chỗ:

- API45-07: nhà cung cấp phiên âm quá thời gian, trả 503 và gợi ý nhập thủ công.
- TC20: cả Qwen và Gemini đều lỗi, trả 503 không có bản nháp.
- API02 `/ready/ai` (của TV5, TC18): `test_startup_warms_once_and_closes_receipt_pool[unavailable]` xác nhận `/ready/ai` trả 503 trong khi `/health` vẫn 200. 503 này chỉ nói Model 1 chưa sẵn sàng, không phải API ngừng.

Kết luận B6: các kỳ vọng ở tầng API của SR_005 khớp với mã và đều đạt. Không thấy lỗi mới. Hai việc còn phụ thuộc người khác: số dư ví thật sau khi lưu cần kết quả `IngestionIT` của TV3, và các mục UI05-05 đến UI05-10 cần ca Flutter của TV4.

## Giới hạn

Các ca trên dùng classifier, Qwen và Gemini giả lập. Chúng chứng minh định tuyến, validation, đường dự phòng và mã lỗi, không đo độ chính xác của model. Chất lượng Model 1 được đánh giá riêng bằng Macro F1 trên tập test lúc huấn luyện.
