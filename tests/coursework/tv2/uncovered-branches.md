# Nhánh Python chưa phủ

Đo bằng coverage.py 7.17.0 với `--branch --source=app`. Đã phủ 1227/1344 nhánh (91.29%). Còn 117 nhánh ở 31 tệp.

Mỗi cặp `a->b` là cạnh từ dòng a sang dòng b chưa được đi qua. Đích âm nghĩa là thoát khỏi hàm bắt đầu ở dòng đó.

Phần lớn nhánh còn lại thuộc ba nhóm. Nhóm thứ nhất là lỗi của dịch vụ ngoài (Gemini, Qwen, Google Places, PostgREST) cần giả lập phản hồi sai dạng. Nhóm thứ hai là mã chạy trên thiết bị (sherpa-onnx) không có trong CI. Nhóm thứ ba là nhánh phòng thủ khi dữ liệu thiếu. Các dòng có rủi ro Trung bình nên được ưu tiên nếu cần tăng độ phủ.

| Tệp | Thiếu / tổng | Cạnh chưa phủ | Lý do chưa phủ | Rủi ro |
| --- | --- | --- | --- | --- |
| `app/infrastructure/ai/places/places_search.py` | 11 / 16 | 57->58, 113->114, 113->115, 152->153, 152->171, 155->156, 155->157, 157->158, 157->159, 176->177, 176->178 | Lọc kết quả Google Places theo rating và mức giá, thiếu API key, giá trị rỗng. Cần giả lập phản hồi HTTP của Google. | Thấp: chỉ ảnh hưởng gợi ý địa điểm trong chat |
| `app/infrastructure/repositories/chat.py` | 11 / 38 | 47->48, 130->131, 161->189, 181->187, 187->161, 187->188, 214->215, 214->216, 284->291, 291->292, 306->307 | Thử lại khi DB thiếu cột (schema cũ) và khi insert không trả dòng nào. Cần giả lập lỗi PostgREST theo thứ tự. | Trung bình: lịch sử chat có thể báo 503 |
| `app/infrastructure/ai/chat/gemini_chat.py` | 10 / 34 | 323->343, 445->446, 471->472, 472->471, 472->473, 474->475, 474->476, 487->-485, 487->488, 494->496 | Mọi model dự phòng đều lỗi, client chưa cấu hình, phản hồi không có candidate hoặc part. Cần giả lập SDK Gemini chi tiết. | Thấp: chat trả ChatUnavailable |
| `app/infrastructure/ai/transaction_parser.py` | 9 / 76 | 128->168, 134->168, 160->161, 162->163, 162->168, 166->167, 166->168, 254->260, 292->294 | Gợi ý danh mục từ đám mây khi classifier cục bộ có độ tin cậy dưới 0,8. CI không gọi Gemini thật. | Thấp: kết quả chỉ là bản nháp, người dùng duyệt |
| `app/infrastructure/repositories/community.py` | 8 / 36 | 23->25, 35->39, 37->39, 241->252, 250->252, 253->255, 295->-287, 381->383 | Nhánh phòng thủ: giá trị None, email không có phần trước @, tranh chấp khóa trùng mà lần đọc lại rỗng, insert không trả dòng. | Thấp |
| `app/domain/management.py` | 7 / 22 | 56->57, 72->73, 98->100, 130->132, 152->153, 169->172, 170->172 | Validator từ chối tổ hợp sai: thiếu client_request_id, pillar không khớp loại, ngày kết thúc trước ngày thực hiện, cận dưới lớn hơn cận trên. | Trung bình: nên bổ sung test, logic thuần dễ kiểm |
| `app/infrastructure/ai/cloud_vlm/qwen_client.py` | 6 / 40 | 81->83, 90->110, 198->199, 315->316, 320->324, 326->327 | Phản hồi Qwen sai dạng: tiền tố json, body không phải object, code khác 200, choice không phải object. | Thấp: lỗi chuyển thành CloudVLMError rồi dự phòng Gemini |
| `app/infrastructure/ai/edge_asr/normalizer.py` | 6 / 44 | 64->65, 81->83, 140->141, 142->143, 142->144, 147->148 | Ngữ pháp số nói hiếm: thiếu số, "linh/lẻ" mơ hồ, số tiền không nguyên. | Thấp: số không đọc được trả về để người dùng sửa |
| `app/application/chat.py` | 5 / 66 | 197->199, 272->273, 274->278, 302->306, 413->414 | Phát hiện prompt injection và JSON lồng trong tin nhắn chat. | Trung bình: nhánh an toàn nên có test riêng |
| `app/infrastructure/ai/cloud_vlm/_gemini.py` | 4 / 14 | 70->71, 72->74, 150->151, 154->156 | Khóa dạng SecretStr, khóa rỗng, SDK trả BaseModel hoặc text rỗng. | Thấp |
| `app/infrastructure/ai/edge_asr/recognizer.py` | 4 / 38 | 39->41, 66->67, 78->79, 83->84 | Giải mã WAV lỗi trên thiết bị: không có chunk, số kênh lạ, file cụt. Cần sherpa-onnx và model PhoWhisper, không có trong CI. | Thấp: chạy offline trên Android |
| `app/infrastructure/repositories/transactions.py` | 4 / 12 | 28->29, 28->32, 37->38, 37->39 | PostgREST trả PGRST103 khi offset vượt số dòng, phải đếm lại. Cần lỗi PostgREST thật. | Trung bình: phân trang vượt cuối danh sách |
| `app/api/v1/ingestion.py` | 3 / 30 | 97->98, 119->120, 134->135 | Ảnh động nhiều frame, Content-Length âm, Content-Type audio sai. Ca 415 audio đã chạy trong Newman API45-02 nhưng Newman không nằm trong số đo coverage.py. | Thấp |
| `app/infrastructure/repositories/budget_plans.py` | 3 / 60 | 40->41, 437->439, 542->541 | Giá trị None quy về 0, lỗi PT409 không có message, ngày phân bổ không khớp. | Thấp |
| `app/infrastructure/repositories/finance.py` | 3 / 8 | 95->96, 97->98, 99->101 | Loại giao dịch transfer trong tổng thu chi và trang thứ hai khi có trên 500 dòng. | Trung bình: người dùng có trên 500 giao dịch |
| `app/application/chat_tools.py` | 2 / 114 | 101->105, 690->694 | Schema tool không phải dict, $ref trỏ tới giá trị không phải dict. | Thấp |
| `app/application/goal_plan.py` | 2 / 36 | 180->181, 260->261 | Kế hoạch không có nhóm, mục tiêu mới thiếu tên hoặc số tiền. | Thấp |
| `app/application/management.py` | 2 / 54 | 85->87, 87->67 | Kiểm tra tham chiếu cho tài nguyên khác categories. | Thấp |
| `app/domain/budget_rebalance.py` | 2 / 44 | 251->252, 317->318 | current_day ngoài kỳ, pillar bằng 0 nhưng có sàn. | Thấp: lớp ứng dụng đã chặn trước |
| `app/domain/chat.py` | 2 / 8 | 119->120, 121->123 | Tỷ lệ nhóm thiếu khóa hoặc tổng khác 100 trong đề xuất của chat. | Thấp |
| `app/domain/transactions.py` | 2 / 12 | 37->38, 39->40 | Chuyển khoản có danh mục, giao dịch thường có ví đích. | Trung bình: đã kiểm ở Java TransactionsIT nhưng chưa có unit test |
| `app/infrastructure/ai/grounding/goal_cost.py` | 2 / 46 | 82->83, 105->107 | Chỉ số trích dẫn nằm ngoài văn bản, đoạn trích xuất hiện nhiều lần. | Thấp |
| `app/api/v1/chat_tools.py` | 1 / 32 | 436->445 | Google Places chưa cấu hình khi chat gọi tool tìm địa điểm. | Thấp |
| `app/application/budget_plan.py` | 1 / 38 | 433->434 | Gọi tạo lựa chọn khi đề xuất không khả thi. Lời gọi sai từ nội bộ. | Thấp |
| `app/application/chat_choices.py` | 1 / 108 | 316->319 | Người dùng bấm chọn mục tiêu đã có trong lượt hiện tại. | Thấp |
| `app/application/use_cases/ingest_receipt.py` | 1 / 10 | 25->26 | Hóa đơn không phải VND từ bộ đọc chính. | Thấp: Gemini dự phòng đã có kiểm tra tương tự |
| `app/domain/goal_plan.py` | 1 / 38 | 205->206 | Mức chi thiết yếu cơ sở bằng 0. | Thấp |
| `app/infrastructure/ai/classifier/preprocessing.py` | 1 / 6 | 14->15 | underthesea tách từ trả về chuỗi rỗng. | Thấp |
| `app/infrastructure/ai/classifier/runtime.py` | 1 / 6 | 56->57 | Cấu hình số luồng CPU cho torch. | Thấp: chỉ cấu hình triển khai |
| `app/infrastructure/ai/cloud_vlm/media_fallback.py` | 1 / 4 | 85->86 | Gemini đọc hóa đơn có tiền tệ khác VND. | Thấp |
| `app/infrastructure/ai/cloud_vlm/schemas.py` | 1 / 2 | 41->42 | Ngày hóa đơn không đúng dạng YYYY-MM-DD. | Thấp |
