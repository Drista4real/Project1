"""Generate the API44–55 collections, environment, fixtures and case table.

Every case is declared once here. Run this script after editing a case, then
run run_tv2.py. The generated files are committed so Newman can run them
without Python.
"""

import csv
import io
import json
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent
COLLECTIONS = ROOT / "collections"
FIXTURES = ROOT / "fixtures"
OWNER, OTHER, NONE = "owner", "other", "none"

GUARD = (
    "if(!/^http:\\/\\/127[.]0[.]0[.]1:[0-9]+$/.test(pm.environment.get('baseUrl')))"
    " { pm.execution.skipRequest(); throw Error('Local fixture only'); }"
)
LOCAL_DAY = (
    "const day=(n)=>{const d=new Date();d.setDate(d.getDate()+n);"
    "return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'"
    "+String(d.getDate()).padStart(2,'0');};"
)


@dataclass
class Case:
    """One request. Rows with ``item`` set are test cases in Testcase API."""

    id: str
    method: str
    path: str
    status: int
    checks: list[str] = field(default_factory=list)
    body: object = None
    raw: str | None = None
    file: str | None = None
    content_type: str | None = None
    auth: str = OWNER
    pre: list[str] = field(default_factory=list)
    item: str = ""
    title: str = ""
    precondition: str = ""
    data: str = ""
    params: str = "—"
    body_text: str = "—"
    expected_body: str = ""
    expected_db: str = "Không thay đổi dữ liệu."
    note: str = ""


def plan(**overrides: object) -> dict:
    """Return valid monthly setup answers with optional overrides."""
    body = {
        "title": "Kế hoạch TV2",
        "total_income": "8000000.00",
        "duration_days": 20,
        "savings_target": "800000.00",
        "fixed_expenses": "3100000.00",
    }
    body.update(overrides)
    return body


def count(total: int, token: str = OWNER) -> Case:
    """Read back how many plans the owner has after a write or a refusal."""
    return Case(
        f"Đọc lại số kế hoạch = {total}",
        "GET",
        "/api/v1/budget-plans",
        200,
        [f"j.total==={total}"],
        auth=token,
    )


def calls(audio: int = 0, primary: int = 0, backup: int = 0) -> Case:
    """Read the provider counters of the harness."""
    return Case(
        f"Đếm lượt gọi nhà cung cấp {audio}/{primary}/{backup}",
        "GET",
        "/__tv2/provider-calls",
        200,
        [
            f"j.audio==={audio}&&j.receipt_primary==={primary}&&j.receipt_backup==={backup}"
        ],
        auth=NONE,
    )


AUTH = "Đã đăng nhập bằng tài khoản thử tv2-owner trên stack cục bộ."
NO_AUTH = "Không gửi Authorization."
PLANS = AUTH + " Có kế hoạch 1 (hiện hành), 2 (đã hủy), 3 (tương lai)."
UNSAVED = "Không ghi sổ. Bản nháp chưa có id."


def api44() -> list[Case]:
    """POST /api/v1/ingestion/text."""
    url = "/api/v1/ingestion/text"
    return [
        Case(
            "TC12-API",
            "POST",
            url,
            200,
            [
                "j.drafts.length===1",
                "j.drafts[0].amount===65000",
                "j.drafts[0].transaction_type==='expense'",
                "!('id' in j.drafts[0])",
            ],
            body={"text": "ăn trưa 65k", "allow_cloud": False},
            item="Bản nháp",
            title="Bóc tách khoản chi",
            precondition=AUTH,
            data="Văn bản tiếng Việt",
            body_text='{"text":"ăn trưa 65k","allow_cloud":false}',
            expected_body=(
                "drafts[0].amount = 65000, transaction_type = expense, không có id."
            ),
            expected_db=UNSAVED,
            note="R08 · TC12 · EP",
        ),
        Case(
            "API44-02",
            "POST",
            url,
            200,
            [
                "j.drafts.length===1",
                "j.drafts[0].amount===null",
                "j.drafts[0].warnings.length>0",
            ],
            body={"text": "cà phê 40k giảm còn 20k", "allow_cloud": False},
            item="Bản nháp",
            title="Tiền không rõ ràng",
            precondition=AUTH,
            data="Hai số tiền trong một câu",
            body_text='{"text":"cà phê 40k giảm còn 20k"}',
            expected_body="amount = null, warnings không rỗng.",
            expected_db=UNSAVED,
            note="R08 · EP",
        ),
        Case(
            "API44-03",
            "POST",
            url,
            422,
            ["j.detail.some(e=>e.loc.includes('text'))"],
            body={"text": ""},
            item="Validate",
            title="Chuỗi rỗng",
            precondition=AUTH,
            data="text rỗng",
            body_text='{"text":""}',
            expected_body="detail chỉ ra lỗi text.",
            note="R08 · BVA min 1",
        ),
        Case(
            "API44-04",
            "POST",
            url,
            401,
            ["typeof j.detail==='string'"],
            body={"text": "ăn trưa 65k"},
            auth=NONE,
            item="Xác thực",
            title="Thiếu phiên",
            precondition=NO_AUTH,
            data="Không token",
            body_text='{"text":"ăn trưa 65k"}',
            expected_body="401, không phân tích văn bản.",
            note="R04 · EP",
        ),
        Case(
            "API44-05",
            "POST",
            url,
            422,
            ["j.detail.some(e=>e.loc.includes('text'))"],
            raw='{"text":"{{longText}}","allow_cloud":false}',
            pre=["pm.variables.set('longText','a'.repeat(2001));"],
            item="Validate",
            title="Văn bản 2001 ký tự",
            precondition=AUTH,
            data="2001 ký tự 'a'",
            body_text='{"text":"a"×2001}',
            expected_body="detail chỉ ra lỗi text.",
            note="R08 · BVA max+1",
        ),
        Case(
            "API44-06",
            "POST",
            url,
            200,
            ["j.drafts.length===1", "j.drafts[0].amount===null"],
            raw='{"text":"{{maxText}}","allow_cloud":false}',
            pre=["pm.variables.set('maxText','a'.repeat(2000));"],
            item="Validate",
            title="Văn bản 2000 ký tự",
            precondition=AUTH,
            data="2000 ký tự 'a'",
            body_text='{"text":"a"×2000}',
            expected_body="200, một bản nháp chưa có số tiền.",
            expected_db=UNSAVED,
            note="R08 · BVA max",
        ),
        Case(
            "API44-07",
            "POST",
            url,
            200,
            ["j.drafts.map(d=>d.amount).join(',')==='65000,35000'"],
            body={"text": "Ăn trưa bún bò 65k, uống trà sữa 35k", "allow_cloud": False},
            item="Bản nháp",
            title="Hai khoản trong một câu",
            precondition=AUTH,
            data="Hai mệnh đề",
            body_text='{"text":"Ăn trưa bún bò 65k, uống trà sữa 35k"}',
            expected_body="Hai bản nháp 65000 và 35000, không cộng gộp.",
            expected_db=UNSAVED,
            note="R08 · EP",
        ),
        Case(
            "API44-08",
            "POST",
            url,
            422,
            ["j.detail==='Nội dung giao dịch không hợp lệ.'"],
            body={"text": "   ", "allow_cloud": False},
            item="Validate",
            title="Chỉ có khoảng trắng",
            precondition=AUTH,
            data="Ba dấu cách",
            body_text='{"text":"   "}',
            expected_body="422, nội dung không hợp lệ, không tạo bản nháp.",
            note="R08 · VP05-01 · EP",
        ),
    ]


def pcm(variable: str, char: str, size: int) -> list[str]:
    """Build a PCM16 body in a variable; each byte pair is one sample."""
    return [f"pm.variables.set('{variable}','{char}'.repeat({size}));"]


def api45() -> list[Case]:
    """POST /api/v1/ingestion/audio."""
    url = "/api/v1/ingestion/audio"
    audio = dict(
        content_type="audio/pcm",
        precondition=AUTH + " Nhà cung cấp phiên âm là bản giả lập.",
    )
    return [
        Case(
            "TC19",
            "POST",
            url,
            422,
            ["j.detail.includes('nhập')"],
            raw="{{silence}}",
            pre=pcm("silence", "\\u0000", 32000),
            item="Validate",
            title="Âm thanh im lặng",
            data="32.000 byte 0",
            body_text="audio/pcm, 32.000 byte 0",
            expected_body="422, gợi ý ghi lại hoặc nhập thủ công.",
            expected_db="Không gọi dịch vụ đám mây (đếm lượt = 0).",
            note="R08 · TC19 · EP",
            **audio,
        ),
        calls(),
        Case(
            "API45-01",
            "POST",
            url,
            200,
            ["j.text==='cà phê 30k'"],
            raw="{{voice}}",
            pre=pcm("voice", "A", 32000),
            item="Phiên âm",
            title="Bản ghi 1 giây hợp lệ",
            data="32.000 byte, biên độ 16705",
            body_text="audio/pcm, 32.000 byte",
            expected_body="200, text là bản phiên âm.",
            expected_db="Gọi nhà cung cấp đúng một lần, không ghi sổ.",
            note="R08 · EP",
            **audio,
        ),
        calls(audio=1),
        Case(
            "API45-02",
            "POST",
            url,
            415,
            ["j.detail.length>0"],
            raw="{{voice}}",
            pre=pcm("voice", "A", 32000),
            content_type="text/plain",
            item="Validate",
            title="Sai Content-Type",
            precondition=AUTH,
            data="text/plain",
            body_text="text/plain, 32.000 byte",
            expected_body="415, định dạng không hỗ trợ.",
            note="R08 · EP",
        ),
        Case(
            "API45-03",
            "POST",
            url,
            401,
            ["typeof j.detail==='string'"],
            raw="{{voice}}",
            pre=pcm("voice", "A", 32000),
            content_type="audio/pcm",
            auth=NONE,
            item="Xác thực",
            title="Thiếu phiên",
            precondition=NO_AUTH,
            data="Không token",
            body_text="audio/pcm, 32.000 byte",
            expected_body="401.",
            note="R04 · EP",
        ),
        Case(
            "API45-04",
            "POST",
            url,
            422,
            ["j.detail.includes('nhập')"],
            raw="{{short}}",
            pre=pcm("short", "A", 7998),
            item="Validate",
            title="Ngắn hơn 0,25 giây",
            data="7.998 byte",
            body_text="audio/pcm, 7.998 byte",
            expected_body="422.",
            note="R08 · BVA min-1",
            **audio,
        ),
        Case(
            "API45-05",
            "POST",
            url,
            200,
            ["j.text==='cà phê 30k'"],
            raw="{{edge}}",
            pre=pcm("edge", "A", 8000),
            item="Validate",
            title="Đúng 0,25 giây",
            data="8.000 byte",
            body_text="audio/pcm, 8.000 byte",
            expected_body="200.",
            expected_db="Không ghi sổ.",
            note="R08 · BVA min",
            **audio,
        ),
        Case(
            "API45-06",
            "POST",
            url,
            413,
            ["j.detail.includes('20 giây')"],
            raw="{{long}}",
            pre=pcm("long", "A", 640002),
            item="Validate",
            title="Dài hơn 20 giây",
            data="640.002 byte",
            body_text="audio/pcm, 640.002 byte",
            expected_body="413, bản ghi tối đa 20 giây.",
            note="R08 · BVA max+1",
            **audio,
        ),
        Case(
            "API45-07",
            "POST",
            url,
            503,
            [
                "j.detail.includes('nhập thủ công')",
                "!pm.response.text().includes('private')",
            ],
            raw="{{slow}}",
            pre=pcm("slow", "B", 32000),
            item="Dự phòng",
            title="Nhà cung cấp quá thời gian",
            data="Bản giả lập trả timeout",
            body_text="audio/pcm, 32.000 byte 'B'",
            expected_body="503, gợi ý nhập thủ công, không lộ chi tiết nhà cung cấp.",
            expected_db="Không ghi sổ.",
            note="R08 · 5xx có kiểm soát",
            **audio,
        ),
        # Only API45-01, API45-05 and API45-07 pass validation and reach it.
        calls(audio=3),
    ]


def api46() -> list[Case]:
    """POST /api/v1/ingestion/receipt."""
    url = "/api/v1/ingestion/receipt"
    pre = AUTH + " Qwen và Gemini là bản giả lập."
    return [
        Case(
            "API46-01",
            "POST",
            url,
            200,
            [
                "j.drafts.length===1",
                "j.drafts[0].source==='QWEN'",
                "j.drafts[0].amount===50000",
            ],
            file="fixtures/receipt-qwen.png",
            content_type="image/png",
            item="Bản nháp",
            title="Qwen đọc được hóa đơn",
            precondition=pre,
            data="PNG 10×10",
            body_text="image/png",
            expected_body="Một bản nháp QWEN, amount = 50000.",
            expected_db=UNSAVED,
            note="R08 · EP",
        ),
        calls(primary=1),
        Case(
            "API46-02",
            "POST",
            url,
            200,
            [
                "j.drafts.length===1",
                "j.drafts[0].source==='GEMINI_IMAGE'",
                "j.drafts[0].occurred_on==='2026-12-14'",
                "j.drafts[0].amount===50000",
                "j.drafts[0].warnings.length>0",
            ],
            file="fixtures/receipt-fallback.png",
            content_type="image/png",
            item="Dự phòng",
            title="Qwen lỗi, Gemini đọc lại",
            precondition=pre,
            data="PNG 11×11, hóa đơn 2 món, ngày 2026-12-14",
            body_text="image/png",
            expected_body=(
                "Đúng một bản nháp GEMINI_IMAGE theo tổng in 50.000, ngày 2026-12-14, "
                "có cảnh báo đối chiếu. Không tách từng món."
            ),
            expected_db=UNSAVED,
            note="R08 · VP05-08 · nhánh dự phòng",
        ),
        calls(primary=2, backup=1),
        Case(
            "TC20",
            "POST",
            url,
            503,
            ["!('drafts' in j)", "!pm.response.text().includes('private')"],
            file="fixtures/receipt-unreadable.png",
            content_type="image/png",
            item="Dự phòng",
            title="Cả hai bộ đọc đều lỗi",
            precondition=pre,
            data="PNG 12×12",
            body_text="image/png",
            expected_body="503, không có bản nháp, không lộ chi tiết nhà cung cấp.",
            expected_db="Không ghi sổ. Gemini chỉ được gọi một lần.",
            note="R08 · TC20 · 5xx",
        ),
        calls(primary=3, backup=2),
        Case(
            "API46-03",
            "POST",
            url,
            415,
            ["j.detail.includes('JPEG')"],
            raw="abc",
            content_type="text/plain",
            item="Validate",
            title="Sai Content-Type",
            precondition=AUTH,
            data="text/plain",
            body_text="abc",
            expected_body="415.",
            note="R08 · EP",
        ),
        Case(
            "API46-04",
            "POST",
            url,
            422,
            ["j.detail.includes('trống')"],
            raw="",
            content_type="image/png",
            item="Validate",
            title="Ảnh rỗng",
            precondition=AUTH,
            data="0 byte",
            body_text="image/png, 0 byte",
            expected_body="422, ảnh trống.",
            note="R08 · BVA",
        ),
        Case(
            "API46-05",
            "POST",
            url,
            422,
            ["j.detail.includes('không khớp')"],
            file="fixtures/receipt-qwen.png",
            content_type="image/jpeg",
            item="Validate",
            title="PNG khai báo là JPEG",
            precondition=AUTH,
            data="PNG gửi kèm image/jpeg",
            body_text="image/jpeg",
            expected_body="422, ảnh không khớp định dạng.",
            note="R08 · EP",
        ),
        Case(
            "API46-06",
            "POST",
            url,
            422,
            ["j.detail.includes('không hợp lệ')"],
            raw="not an image",
            content_type="image/png",
            item="Validate",
            title="Dữ liệu không phải ảnh",
            precondition=AUTH,
            data="Chuỗi văn bản",
            body_text="image/png",
            expected_body="422.",
            note="R08 · EP",
        ),
        Case(
            "API46-07",
            "POST",
            url,
            401,
            ["typeof j.detail==='string'"],
            file="fixtures/receipt-qwen.png",
            content_type="image/png",
            auth=NONE,
            item="Xác thực",
            title="Thiếu phiên",
            precondition=NO_AUTH,
            data="Không token",
            body_text="image/png",
            expected_body="401.",
            note="R04 · EP",
        ),
        calls(primary=3, backup=2),
    ]


def api47() -> list[Case]:
    """POST /api/v1/budget-plans."""
    url = "/api/v1/budget-plans"
    created = "Thêm đúng một kế hoạch ACTIVE."
    key = "6f1c1f3e-7d43-4a3e-9d5f-2a0a9e5b7c11"
    return [
        Case(
            "API47-01",
            "POST",
            url,
            201,
            [
                "j.plan.id===4",
                "j.plan.status==='ACTIVE'",
                "Number(j.plan.spendable_budget)===4100000",
                "Number(j.plan.daily_allowance)===205000",
                "j.plan.groups.length===3",
                "j.plan.groups.reduce((s,g)=>s+Number(g.daily_amount),0)===205000",
            ],
            body=plan(),
            item="Tạo kế hoạch",
            title="Thiết lập hợp lệ",
            precondition=PLANS,
            data="Thu 8.000.000, cố định 3.100.000, để dành 800.000, 20 ngày",
            body_text=json.dumps(plan(), ensure_ascii=False),
            expected_body=(
                "201, chi được 4.100.000, mỗi ngày 205.000, 3 nhóm cộng đúng 205.000."
            ),
            expected_db=created + " Tổng kế hoạch 3 → 4.",
            note="R06 · EP",
        ),
        count(4),
        Case(
            "API47-02",
            "POST",
            url,
            422,
            ["typeof j.detail==='string'"],
            body=plan(savings_target="5000000.00"),
            item="Validate",
            title="Không đủ tiền chi",
            precondition=PLANS,
            data="Để dành 5.000.000",
            body_text='{"savings_target":"5000000.00",…}',
            expected_body="422, thu nhập phải lớn hơn cố định cộng để dành.",
            expected_db="Không tạo kế hoạch. Tổng vẫn 4.",
            note="R06 · EP",
        ),
        count(4),
        Case(
            "API47-03",
            "POST",
            url,
            422,
            ["j.detail.some(e=>e.loc.includes('group_ratios'))"],
            body=plan(group_ratios={"food": 60, "transport": 15, "lifestyle": 20}),
            item="Validate",
            title="Tỷ lệ nhóm khác 100",
            precondition=PLANS,
            data="60/15/20",
            body_text='{"group_ratios":{"food":60,"transport":15,"lifestyle":20},…}',
            expected_body="422 tại group_ratios.",
            expected_db="Không tạo kế hoạch.",
            note="R06 · bảng quyết định",
        ),
        Case(
            "API47-04",
            "POST",
            url,
            422,
            ["j.detail.some(e=>e.loc.includes('duration_days'))"],
            body=plan(duration_days=0),
            item="Validate",
            title="Số ngày = 0",
            precondition=PLANS,
            data="duration_days = 0",
            body_text='{"duration_days":0,…}',
            expected_body="422 tại duration_days.",
            expected_db="Không tạo kế hoạch.",
            note="R06 · BVA min-1",
        ),
        Case(
            "API47-05",
            "POST",
            url,
            422,
            ["j.detail.some(e=>e.loc.includes('duration_days'))"],
            body=plan(duration_days=366),
            item="Validate",
            title="Số ngày = 366",
            precondition=PLANS,
            data="duration_days = 366",
            body_text='{"duration_days":366,…}',
            expected_body="422 tại duration_days.",
            expected_db="Không tạo kế hoạch.",
            note="R06 · BVA max+1",
        ),
        Case(
            "API47-06",
            "POST",
            url,
            201,
            ["j.plan.id===5", "j.plan.duration_days===365"],
            body=plan(duration_days=365),
            item="Validate",
            title="Số ngày = 365",
            precondition=PLANS,
            data="duration_days = 365",
            body_text='{"duration_days":365,…}',
            expected_body="201.",
            expected_db=created + " Tổng 4 → 5.",
            note="R06 · BVA max",
        ),
        Case(
            "API47-07",
            "POST",
            url,
            201,
            ["j.plan.id===6"],
            body=plan(idempotency_key=key),
            item="Ghi lặp",
            title="Gửi lần đầu với idempotency_key",
            precondition=PLANS,
            data="Khóa UUID cố định",
            body_text='{"idempotency_key":"6f1c…7c11",…}',
            expected_body="201, id = 6.",
            expected_db=created + " Tổng 5 → 6.",
            note="R06 · trạng thái",
        ),
        Case(
            "API47-08",
            "POST",
            url,
            201,
            ["j.plan.id===6"],
            body=plan(idempotency_key=key),
            item="Ghi lặp",
            title="Gửi lại cùng idempotency_key",
            precondition="Đã chạy API47-07.",
            data="Cùng khóa UUID",
            body_text='{"idempotency_key":"6f1c…7c11",…}',
            expected_body="Trả lại kế hoạch id = 6.",
            expected_db="Không tạo bản ghi mới. Tổng vẫn 6.",
            note="R06 · trạng thái",
        ),
        count(6),
        Case(
            "API47-09",
            "POST",
            url,
            422,
            ["j.detail.some(e=>e.loc.includes('user_id'))"],
            body=plan(user_id="tv2-other"),
            item="Bảo mật",
            title="Gửi kèm user_id",
            precondition=PLANS,
            data="Thêm user_id của người khác",
            body_text='{"user_id":"tv2-other",…}',
            expected_body="422, trường lạ bị từ chối.",
            expected_db="Không tạo kế hoạch cho ai.",
            note="R04 · chống gán hàng loạt",
        ),
        Case(
            "API47-10",
            "POST",
            url,
            401,
            ["typeof j.detail==='string'"],
            body=plan(),
            auth=NONE,
            item="Xác thực",
            title="Thiếu phiên",
            precondition=NO_AUTH,
            data="Không token",
            body_text="Thiết lập hợp lệ",
            expected_body="401.",
            expected_db="Không tạo kế hoạch.",
            note="R04 · EP",
        ),
        count(6),
        count(1, OTHER),
    ]


def api48() -> list[Case]:
    """GET /api/v1/budget-plans."""
    url = "/api/v1/budget-plans"
    rows = [
        (
            "API48-01",
            "",
            200,
            ["j.total===3", "j.items.map(p=>p.id).join(',')==='3,2,1'"],
            "Tất cả kế hoạch",
            "total = 3, id giảm dần 3, 2, 1.",
            "R06 · EP",
        ),
        (
            "API48-02",
            "active=true",
            200,
            [
                "j.total===2",
                "j.items.every(p=>['ACTIVE','REBALANCED'].includes(p.status))",
            ],
            "Chỉ kế hoạch mở",
            "total = 2, không có CANCELLED.",
            "R06 · bảng quyết định",
        ),
        (
            "API48-03",
            "limit=1&offset=1",
            200,
            ["j.total===3", "j.items.length===1", "j.items[0].id===2"],
            "Trang thứ hai cỡ 1",
            "Một dòng id = 2, total = 3.",
            "R06 · EP",
        ),
        (
            "API48-04",
            "limit=0",
            422,
            ["j.detail.some(e=>e.loc.includes('limit'))"],
            "limit = 0",
            "422 tại limit.",
            "R03 · BVA min-1",
        ),
        (
            "API48-05",
            "limit=1",
            200,
            ["j.items.length===1"],
            "limit = 1",
            "200, một dòng.",
            "R03 · BVA min",
        ),
        (
            "API48-06",
            "limit=100",
            200,
            ["j.items.length===3", "j.limit===100"],
            "limit = 100",
            "200, đủ 3 dòng.",
            "R03 · BVA max",
        ),
        (
            "API48-07",
            "limit=101",
            422,
            ["j.detail.some(e=>e.loc.includes('limit'))"],
            "limit = 101",
            "422 tại limit.",
            "R03 · BVA max+1",
        ),
        (
            "API48-08",
            "offset=-1",
            422,
            ["j.detail.some(e=>e.loc.includes('offset'))"],
            "offset = -1",
            "422 tại offset.",
            "R03 · BVA",
        ),
    ]
    cases = [
        Case(
            i,
            "GET",
            url + (f"?{q}" if q else ""),
            s,
            c,
            item="Danh sách",
            title=t,
            precondition=PLANS,
            data="Query",
            params=q or "—",
            expected_body=e,
            note=n,
        )
        for i, q, s, c, t, e, n in rows
    ]
    cases += [
        Case(
            "API48-09",
            "GET",
            url,
            200,
            ["j.total===1", "j.items[0].id===11"],
            auth=OTHER,
            item="Cách ly",
            title="Người dùng khác chỉ thấy kế hoạch của mình",
            precondition="Đăng nhập tv2-other, có kế hoạch 11.",
            data="Token tv2-other",
            expected_body="total = 1, chỉ id 11.",
            note="R04 · cách ly dữ liệu",
        ),
        Case(
            "API48-10",
            "GET",
            url,
            401,
            ["typeof j.detail==='string'"],
            auth=NONE,
            item="Xác thực",
            title="Thiếu phiên",
            precondition=NO_AUTH,
            data="Không token",
            expected_body="401.",
            note="R04 · EP",
        ),
    ]
    return cases


def api49() -> list[Case]:
    """POST /api/v1/budget-plans/preview."""
    url = "/api/v1/budget-plans/preview"
    return [
        Case(
            "API49-01",
            "POST",
            url,
            200,
            [
                "Number(j.spendable_budget)===4100000",
                "Number(j.daily_allowance)===205000",
                "Number(j.survival_floor)===155000",
                "j.groups.length===3",
            ],
            body=plan(),
            item="Xem trước",
            title="Thiết lập hợp lệ",
            precondition=PLANS,
            data="Như API47-01",
            body_text="Như API47-01",
            expected_body="Chi được 4.100.000, mỗi ngày 205.000, sàn 155.000.",
            expected_db="Không lưu kế hoạch. Tổng vẫn 3.",
            note="R06 · EP",
        ),
        count(3),
        Case(
            "API49-02",
            "POST",
            url,
            422,
            [
                "j.detail==='Số tiền hiện có phải nhiều hơn chi cố định "
                "và tiền để dành.'"
            ],
            body=plan(savings_target="4900000.00"),
            item="Validate",
            title="Chi được bằng 0",
            precondition=PLANS,
            data="8.000.000 − 3.100.000 − 4.900.000 = 0",
            body_text='{"savings_target":"4900000.00",…}',
            expected_body="422 với thông báo chưa đủ tiền.",
            note="R06 · BVA",
        ),
        Case(
            "API49-03",
            "POST",
            url,
            200,
            ["Number(j.spendable_budget)===0.01"],
            body=plan(savings_target="4899999.99"),
            item="Validate",
            title="Chi được 0,01 đ",
            precondition=PLANS,
            data="Để dành 4.899.999,99",
            body_text='{"savings_target":"4899999.99",…}',
            expected_body="200, chi được 0,01.",
            expected_db="Không lưu kế hoạch.",
            note="R06 · BVA",
        ),
        Case(
            "API49-04",
            "POST",
            url,
            422,
            ["j.detail.some(e=>e.loc.includes('total_income'))"],
            body=plan(total_income="-1.00"),
            item="Validate",
            title="Thu nhập âm",
            precondition=PLANS,
            data="total_income = -1",
            body_text='{"total_income":"-1.00",…}',
            expected_body="422 tại total_income.",
            note="R02 · EP",
        ),
        Case(
            "API49-05",
            "POST",
            url,
            401,
            ["typeof j.detail==='string'"],
            body=plan(),
            auth=NONE,
            item="Xác thực",
            title="Thiếu phiên",
            precondition=NO_AUTH,
            data="Không token",
            body_text="Như API47-01",
            expected_body="401.",
            note="R04 · EP",
        ),
        count(3),
    ]


def api50() -> list[Case]:
    """GET /api/v1/budget-plans/setup-defaults."""
    url = "/api/v1/budget-plans/setup-defaults"
    day = [LOCAL_DAY]
    return [
        Case(
            "API50-01",
            "GET",
            url,
            200,
            [
                "Number(j.available_balance)===8000000",
                "j.has_plans===true",
                "Array.isArray(j.fixed_expenses)",
                "Number(j.monthly_savings_target)===0",
            ],
            item="Gợi ý",
            title="Không gửi ngày",
            precondition=PLANS + " Số dư ví 8.000.000.",
            data="Không query",
            expected_body="available_balance = 8.000.000, has_plans = true.",
            note="R06 · EP",
        ),
        Case(
            "API50-02",
            "GET",
            url + "?today={{plus1}}",
            200,
            ["Number(j.available_balance)===8000000"],
            pre=day + ["pm.variables.set('plus1',day(1));"],
            item="Validate",
            title="Ngày mai theo máy khách",
            precondition=AUTH,
            data="today = ngày máy chủ + 1",
            params="today=+1 ngày",
            expected_body="200.",
            note="R06 · BVA max",
        ),
        Case(
            "API50-03",
            "GET",
            url + "?today={{plus2}}",
            422,
            ["j.detail==='Ngày hiện tại không hợp lệ.'"],
            pre=day + ["pm.variables.set('plus2',day(2));"],
            item="Validate",
            title="Lệch hai ngày",
            precondition=AUTH,
            data="today = ngày máy chủ + 2",
            params="today=+2 ngày",
            expected_body="422, ngày không hợp lệ.",
            note="R06 · BVA max+1",
        ),
        Case(
            "API50-04",
            "GET",
            url + "?today={{minus2}}",
            422,
            ["j.detail==='Ngày hiện tại không hợp lệ.'"],
            pre=day + ["pm.variables.set('minus2',day(-2));"],
            item="Validate",
            title="Lùi hai ngày",
            precondition=AUTH,
            data="today = ngày máy chủ − 2",
            params="today=−2 ngày",
            expected_body="422.",
            note="R06 · BVA min-1",
        ),
        Case(
            "API50-05",
            "GET",
            url + "?today=abc",
            422,
            ["j.detail.some(e=>e.loc.includes('today'))"],
            item="Validate",
            title="Ngày sai định dạng",
            precondition=AUTH,
            data="today=abc",
            params="today=abc",
            expected_body="422 tại today.",
            note="R06 · EP",
        ),
        Case(
            "API50-06",
            "GET",
            url,
            401,
            ["typeof j.detail==='string'"],
            auth=NONE,
            item="Xác thực",
            title="Thiếu phiên",
            precondition=NO_AUTH,
            data="Không token",
            expected_body="401.",
            note="R04 · EP",
        ),
    ]


def api51() -> list[Case]:
    """GET /api/v1/budget-plans/current."""
    url = "/api/v1/budget-plans/current"
    return [
        Case(
            "API51-01",
            "GET",
            url,
            200,
            ["j.plan.id===1", "j.plan.status==='ACTIVE'"],
            item="Chọn kế hoạch",
            title="Bỏ qua kế hoạch đã hủy và tương lai",
            precondition=PLANS,
            data="Ba kế hoạch của tv2-owner",
            expected_body="plan.id = 1.",
            note="R06 · TC08/TC24 · bảng quyết định",
        ),
        Case(
            "API51-02",
            "GET",
            url,
            200,
            ["j.plan===null"],
            auth=OTHER,
            item="Chọn kế hoạch",
            title="Chỉ có kế hoạch tương lai",
            precondition="Đăng nhập tv2-other, chỉ có kế hoạch 11 bắt đầu sau 2 ngày.",
            data="Token tv2-other",
            expected_body="plan = null.",
            note="R06 · TC22",
        ),
        Case(
            "API51-03",
            "GET",
            url,
            401,
            ["typeof j.detail==='string'"],
            auth=NONE,
            item="Xác thực",
            title="Thiếu phiên",
            precondition=NO_AUTH,
            data="Không token",
            expected_body="401.",
            note="R04 · EP",
        ),
    ]


def by_id(
    number: int, suffix: str, item: str, first: list[str], noun: str
) -> list[Case]:
    """Read one plan: found, missing, malformed, another owner's, no session."""
    base = "/api/v1/budget-plans/{}" + suffix
    api = f"API{number}"
    return [
        Case(
            f"{api}-01",
            "GET",
            base.format(1),
            200,
            first,
            item="Đọc",
            title=f"{noun} của kế hoạch 1",
            precondition=PLANS,
            data="plan_id = 1",
            params="plan_id=1",
            expected_body=f"200, {noun} đúng.",
            note="R06 · EP",
        ),
        Case(
            f"{api}-02",
            "GET",
            base.format(999),
            404,
            ["typeof j.detail==='string'"],
            item="Đọc",
            title="Kế hoạch không tồn tại",
            precondition=PLANS,
            data="plan_id = 999",
            params="plan_id=999",
            expected_body="404.",
            note="R06 · EP",
        ),
        Case(
            f"{api}-03",
            "GET",
            base.format("abc"),
            422,
            ["j.detail.some(e=>e.loc.includes('plan_id'))"],
            item="Validate",
            title="plan_id không phải số",
            precondition=PLANS,
            data="plan_id = abc",
            params="plan_id=abc",
            expected_body="422 tại plan_id.",
            note="R06 · EP",
        ),
        Case(
            f"{api}-04",
            "GET",
            base.format(1),
            404,
            ["typeof j.detail==='string'"],
            auth=OTHER,
            item="Cách ly",
            title="Người khác đọc kế hoạch 1",
            precondition="Đăng nhập tv2-other.",
            data="Token tv2-other, plan_id = 1",
            params="plan_id=1",
            expected_body="404, không lộ dữ liệu.",
            note="R04 · cách ly dữ liệu",
        ),
        Case(
            f"{api}-05",
            "GET",
            base.format(1),
            401,
            ["typeof j.detail==='string'"],
            auth=NONE,
            item="Xác thực",
            title="Thiếu phiên",
            precondition=NO_AUTH,
            data="Không token",
            params="plan_id=1",
            expected_body="401.",
            note="R04 · EP",
        ),
    ]


def api55() -> list[Case]:
    """POST /api/v1/budget-plans/{plan_id}/purchase-impact."""
    url = "/api/v1/budget-plans/{}/purchase-impact"
    pre = (
        PLANS
        + " Hôm nay là ngày 3/7 của kế hoạch 1. Đã chi 700.000 mỗi ngày trước đó, "
        "còn R = 4.200.000 cho 5 ngày, hạn mức 800.000/ngày, sàn 200.000/ngày."
    )

    def buy(amount: str) -> dict:
        return {"plan_id": 1, "current_day": 3, "amount": amount}

    return [
        Case(
            "API55-01",
            "POST",
            url.format(1),
            200,
            [
                "j.level==='SAFE'",
                "j.remaining_days===5",
                "Number(j.remaining_balance)===4200000",
            ],
            body=buy("300000.00"),
            item="Mô phỏng",
            title="Mua 300.000 vẫn an toàn",
            precondition=pre,
            data="A = 3.900.000 ≤ 4.000.000",
            body_text='{"amount":"300000.00","current_day":3}',
            expected_body="level = SAFE.",
            expected_db="Chỉ mô phỏng, không ghi.",
            note="R07 · bảng quyết định",
        ),
        Case(
            "API55-02",
            "POST",
            url.format(1),
            200,
            ["j.level==='WARNING_REBALANCE_NEEDED'"],
            body=buy("100000.00"),
            item="Mô phỏng",
            title="Mua 100.000 cần cân nhắc",
            precondition=pre,
            data="A = 4.100.000 > 4.000.000",
            body_text='{"amount":"100000.00"}',
            expected_body="level = WARNING_REBALANCE_NEEDED.",
            expected_db="Chỉ mô phỏng, không ghi.",
            note="R07 · bảng quyết định",
        ),
        Case(
            "API55-03",
            "POST",
            url.format(1),
            200,
            ["j.level==='CRITICAL_DANGER'"],
            body=buy("3500000.00"),
            item="Mô phỏng",
            title="Mua 3.500.000 dưới sàn",
            precondition=pre,
            data="A = 700.000 < 1.000.000",
            body_text='{"amount":"3500000.00"}',
            expected_body="level = CRITICAL_DANGER.",
            expected_db="Chỉ mô phỏng, không ghi.",
            note="R07 · bảng quyết định",
        ),
        Case(
            "API55-04",
            "POST",
            url.format(3),
            409,
            ["j.detail==='Kế hoạch này không phải kế hoạch hiện hành.'"],
            body=buy("100000.00"),
            item="Trạng thái",
            title="Kế hoạch tương lai",
            precondition=pre,
            data="plan_id = 3",
            params="plan_id=3",
            body_text='{"amount":"100000.00"}',
            expected_body="409, không phải kế hoạch hiện hành.",
            note="R06 · trạng thái",
        ),
        Case(
            "API55-05",
            "POST",
            url.format(1),
            422,
            ["j.detail.some(e=>e.loc.includes('amount'))"],
            body=buy("0"),
            item="Validate",
            title="Số tiền bằng 0",
            precondition=pre,
            data="amount = 0",
            body_text='{"amount":"0"}',
            expected_body="422 tại amount.",
            note="R02 · BVA",
        ),
        Case(
            "API55-06",
            "POST",
            url.format(1),
            200,
            ["j.level==='WARNING_REBALANCE_NEEDED'"],
            body=buy("0.01"),
            item="Validate",
            title="Số tiền 0,01",
            precondition=pre,
            data="amount = 0,01",
            body_text='{"amount":"0.01"}',
            expected_body="200.",
            expected_db="Chỉ mô phỏng, không ghi.",
            note="R02 · BVA",
        ),
        Case(
            "API55-07",
            "POST",
            url.format(1),
            409,
            ["j.detail==='Chưa có kế hoạch hiện hành.'"],
            body=buy("100000.00"),
            auth=OTHER,
            item="Cách ly",
            title="Người khác mô phỏng trên kế hoạch 1",
            precondition="Đăng nhập tv2-other, không có kế hoạch hiện hành.",
            data="Token tv2-other",
            body_text='{"amount":"100000.00"}',
            expected_body="409, không dùng kế hoạch của người khác.",
            note="R04 · cách ly dữ liệu",
        ),
        Case(
            "API55-08",
            "POST",
            url.format(1),
            401,
            ["typeof j.detail==='string'"],
            body=buy("100000.00"),
            auth=NONE,
            item="Xác thực",
            title="Thiếu phiên",
            precondition=NO_AUTH,
            data="Không token",
            body_text='{"amount":"100000.00"}',
            expected_body="401.",
            note="R04 · EP",
        ),
    ]


SUITES = {
    44: ("POST /api/v1/ingestion/text", api44),
    45: ("POST /api/v1/ingestion/audio", api45),
    46: ("POST /api/v1/ingestion/receipt", api46),
    47: ("POST /api/v1/budget-plans", api47),
    48: ("GET /api/v1/budget-plans", api48),
    49: ("POST /api/v1/budget-plans/preview", api49),
    50: ("GET /api/v1/budget-plans/setup-defaults", api50),
    51: ("GET /api/v1/budget-plans/current", api51),
    52: (
        "GET /api/v1/budget-plans/{plan_id}",
        lambda: by_id(
            52, "", "Đọc", ["j.plan.id===1", "j.plan.groups.length===3"], "Kế hoạch"
        ),
    ),
    53: (
        "GET /api/v1/budget-plans/{plan_id}/allocations",
        lambda: by_id(
            53,
            "/allocations",
            "Đọc",
            [
                "j.items.length===21",
                "j.items.filter(a=>a.day_index===1)"
                ".reduce((s,a)=>s+Number(a.amount),0)===800000",
            ],
            "Phân bổ ngày",
        ),
    ),
    54: (
        "GET /api/v1/budget-plans/{plan_id}/events",
        lambda: by_id(
            54,
            "/events",
            "Đọc",
            [
                "j.items.length===1",
                "j.items[0].event_type==='CREATED'",
                "j.items[0].plan_id===1",
            ],
            "Nhật ký",
        ),
    ),
    55: ("POST /api/v1/budget-plans/{plan_id}/purchase-impact", api55),
}


def item(case: Case) -> dict:
    """Build one Postman v2.1 request with its assertions."""
    headers = []
    request: dict = {"method": case.method, "url": "{{baseUrl}}" + case.path}
    if case.body is not None:
        headers.append({"key": "Content-Type", "value": "application/json"})
        request["body"] = {
            "mode": "raw",
            "raw": json.dumps(case.body, ensure_ascii=False),
        }
    elif case.raw is not None:
        headers.append(
            {"key": "Content-Type", "value": case.content_type or "application/json"}
        )
        request["body"] = {"mode": "raw", "raw": case.raw}
    elif case.file is not None:
        headers.append({"key": "Content-Type", "value": case.content_type})
        request["body"] = {"mode": "file", "file": {"src": case.file}}
    if headers:
        request["header"] = headers
    if case.auth == NONE:
        request["auth"] = {"type": "noauth"}
    elif case.auth == OTHER:
        request["auth"] = {
            "type": "bearer",
            "bearer": [{"key": "token", "value": "{{otherToken}}", "type": "string"}],
        }
    tests = [
        f'pm.test("{case.id} HTTP {case.status}",'
        f"()=>pm.response.to.have.status({case.status}));"
    ]
    if case.checks:
        tests.append("const j=pm.response.json();")
        tests += [
            f'pm.test("{case.id} · {check}",'
            f"()=>pm.expect(Boolean({check})).to.eql(true));"
            for check in case.checks
        ]
    events = [{"listen": "test", "script": {"type": "text/javascript", "exec": tests}}]
    if case.pre:
        events.insert(
            0,
            {
                "listen": "prerequest",
                "script": {"type": "text/javascript", "exec": case.pre},
            },
        )
    return {"name": case.id, "request": request, "event": events}


def collection(number: int, endpoint: str, cases: list[Case]) -> dict:
    """Wrap the cases of one API into an independent collection."""
    return {
        "info": {
            "name": f"API{number} | TV2 | {endpoint}",
            "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
            "description": (
                "Run with run_tv2.py on a fresh in-memory stack. "
                "Local test tokens only."
            ),
        },
        "auth": {
            "type": "bearer",
            "bearer": [{"key": "token", "value": "{{token}}", "type": "string"}],
        },
        "item": [item(case) for case in cases],
        "event": [
            {
                "listen": "prerequest",
                "script": {"type": "text/javascript", "exec": [GUARD]},
            }
        ],
    }


def write_fixtures() -> None:
    """Write the three receipt images; the width selects the provider outcome."""
    FIXTURES.mkdir(exist_ok=True)
    for name, size in (("qwen", 10), ("fallback", 11), ("unreadable", 12)):
        image = io.BytesIO()
        Image.new("RGB", (size, size), "white").save(image, format="PNG")
        (FIXTURES / f"receipt-{name}.png").write_bytes(image.getvalue())


COLUMNS = [
    "API",
    "Endpoint",
    "ID",
    "Item",
    "Testcase Name",
    "Precondition",
    "Test data",
    "Params",
    "Body",
    "Status code",
    "Expected body",
    "Expected Database",
    "Note",
]


def main() -> None:
    """Write every generated file next to this script."""
    COLLECTIONS.mkdir(exist_ok=True)
    write_fixtures()
    environment = {
        "name": "TV2 • FastAPI local",
        "values": [
            {"key": "baseUrl", "value": "http://127.0.0.1:8765", "enabled": True},
            {"key": "token", "value": "tv2-owner-token", "enabled": True},
            {"key": "otherToken", "value": "tv2-other-token", "enabled": True},
        ],
        "_postman_variable_scope": "environment",
    }
    (ROOT / "TV2.postman_environment.json").write_text(
        json.dumps(environment, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    with open(ROOT / "api_cases.csv", "w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(COLUMNS)
        for number, (endpoint, build) in SUITES.items():
            cases = build()
            path = COLLECTIONS / f"API{number}.postman_collection.json"
            path.write_text(
                json.dumps(
                    collection(number, endpoint, cases), ensure_ascii=False, indent=2
                )
                + "\n",
                encoding="utf-8",
            )
            for case in cases:
                if case.item:
                    writer.writerow(
                        [
                            f"API{number}",
                            endpoint,
                            case.id,
                            case.item,
                            case.title,
                            case.precondition,
                            case.data,
                            case.params,
                            case.body_text,
                            case.status,
                            case.expected_body,
                            case.expected_db,
                            case.note,
                        ]
                    )


if __name__ == "__main__":
    main()
