# Nhánh Python chưa phủ sau B2

Đo bằng coverage.py 7.17.0 với `--branch --source=app`. Đã phủ 1216/1344 nhánh (90.48%). Còn 128 nhánh ở 32 tệp.

Mỗi cặp `a->b` là cạnh từ dòng a sang dòng b chưa được đi qua. Đích âm nghĩa là thoát khỏi hàm bắt đầu ở dòng đó.
Lý do từng nhánh được bổ sung ở B5.

| Tệp | Thiếu / tổng nhánh | Cạnh chưa phủ |
| --- | --- | --- |
| `app/api/dependencies.py` | 11 / 16 | 39->40, 55->56, 62->63, 70->71, 70->72, 72->73, 72->76, 76->77, 76->78, 78->79, 78->80 |
| `app/infrastructure/ai/places/places_search.py` | 11 / 16 | 57->58, 113->114, 113->115, 152->153, 152->171, 155->156, 155->157, 157->158, 157->159, 176->177, 176->178 |
| `app/infrastructure/repositories/chat.py` | 11 / 38 | 47->48, 130->131, 161->189, 181->187, 187->161, 187->188, 214->215, 214->216, 284->291, 291->292, 306->307 |
| `app/infrastructure/ai/chat/gemini_chat.py` | 10 / 34 | 323->343, 445->446, 471->472, 472->471, 472->473, 474->475, 474->476, 487->-485, 487->488, 494->496 |
| `app/infrastructure/ai/transaction_parser.py` | 9 / 76 | 128->168, 134->168, 160->161, 162->163, 162->168, 166->167, 166->168, 254->260, 292->294 |
| `app/infrastructure/repositories/community.py` | 8 / 36 | 23->25, 35->39, 37->39, 241->252, 250->252, 253->255, 295->-287, 381->383 |
| `app/domain/management.py` | 7 / 22 | 56->57, 72->73, 98->100, 130->132, 152->153, 169->172, 170->172 |
| `app/infrastructure/ai/cloud_vlm/qwen_client.py` | 6 / 40 | 81->83, 90->110, 198->199, 315->316, 320->324, 326->327 |
| `app/infrastructure/ai/edge_asr/normalizer.py` | 6 / 44 | 64->65, 81->83, 140->141, 142->143, 142->144, 147->148 |
| `app/application/chat.py` | 5 / 66 | 197->199, 272->273, 274->278, 302->306, 413->414 |
| `app/infrastructure/ai/cloud_vlm/_gemini.py` | 4 / 14 | 70->71, 72->74, 150->151, 154->156 |
| `app/infrastructure/ai/edge_asr/recognizer.py` | 4 / 38 | 39->41, 66->67, 78->79, 83->84 |
| `app/infrastructure/repositories/transactions.py` | 4 / 12 | 28->29, 28->32, 37->38, 37->39 |
| `app/api/v1/ingestion.py` | 3 / 30 | 97->98, 119->120, 134->135 |
| `app/infrastructure/repositories/budget_plans.py` | 3 / 60 | 40->41, 437->439, 542->541 |
| `app/infrastructure/repositories/finance.py` | 3 / 8 | 95->96, 97->98, 99->101 |
| `app/application/chat_tools.py` | 2 / 114 | 101->105, 690->694 |
| `app/application/goal_plan.py` | 2 / 36 | 180->181, 260->261 |
| `app/application/management.py` | 2 / 54 | 85->87, 87->67 |
| `app/domain/budget_rebalance.py` | 2 / 44 | 251->252, 317->318 |
| `app/domain/chat.py` | 2 / 8 | 119->120, 121->123 |
| `app/domain/transactions.py` | 2 / 12 | 37->38, 39->40 |
| `app/infrastructure/ai/grounding/goal_cost.py` | 2 / 46 | 82->83, 105->107 |
| `app/api/v1/chat_tools.py` | 1 / 32 | 436->445 |
| `app/application/budget_plan.py` | 1 / 38 | 433->434 |
| `app/application/chat_choices.py` | 1 / 108 | 316->319 |
| `app/application/use_cases/ingest_receipt.py` | 1 / 10 | 25->26 |
| `app/domain/goal_plan.py` | 1 / 38 | 205->206 |
| `app/infrastructure/ai/classifier/preprocessing.py` | 1 / 6 | 14->15 |
| `app/infrastructure/ai/classifier/runtime.py` | 1 / 6 | 56->57 |
| `app/infrastructure/ai/cloud_vlm/media_fallback.py` | 1 / 4 | 85->86 |
| `app/infrastructure/ai/cloud_vlm/schemas.py` | 1 / 2 | 41->42 |
