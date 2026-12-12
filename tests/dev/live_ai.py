"""Explicit live checks for the local demo. Two tests can incur provider charges."""

import json
from io import BytesIO
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from dev.local import demo


def snapshot(api):
    return api.request("GET", "/overview"), api.records("transactions")


@pytest.fixture(scope="module")
def api():
    # Use the current demo identity without seeding, registering or resetting.
    values = dict(line.split("=", 1) for line in demo.ENV.read_text().splitlines())
    if values.get("LOCAL_DEMO") != demo.PROJECT:
        pytest.fail("Start the local demo before testing.")
    client = demo.LocalApi(values["TEST_ANON_KEY"])
    session = client.request(
        "POST",
        "/token?grant_type=password",
        json.loads((demo.RUNTIME / "login.json").read_text()),
        auth=True,
    )
    client.token = session["access_token"]
    before = snapshot(client)
    yield client
    if snapshot(client) != before:
        pytest.fail(
            "The demo overview or transaction list changed during draft checks."
        )


def test_local_model(api):
    with urlopen("http://127.0.0.1:18000/health", timeout=5) as response:
        assert json.load(response)["status"] == "ok"
    demo.verify_ai(api)


def test_sign_in_required():
    with pytest.raises(HTTPError) as error:
        demo.LocalApi("").request("POST", "/ingestion/text", {"text": "ăn trưa 40k"})
    assert error.value.code == 401


def test_gemini_income(api):
    # A synthetic income outside the expense classifier and salary keyword rules.
    body = {
        "text": "thu nhập từ thiết kế logo 12tr",
        "categories": [
            {"name": "Thiết kế", "is_income": True},
            {"name": "Lương", "is_income": True},
        ],
    }
    (draft,) = api.request("POST", "/ingestion/text", body)["drafts"]
    assert draft["source"] == "GEMINI"
    assert draft["transaction_type"] == "income"
    assert draft["category"] == "Thiết kế"
    assert draft["amount"] == 12_000_000


def test_qwen_receipt(api):
    from PIL import Image, ImageDraw, ImageFont

    # In-memory test fixture only. No filesystem input or personal receipt.
    image = Image.new("RGB", (720, 420), "white")
    draw = ImageDraw.Draw(image)
    draw.multiline_text(
        (44, 38),
        "DEMO CAFE\nRECEIPT   12/10/2026\n\n"
        "Coffee        1 x 40000 VND\n\nTOTAL: 40000 VND",
        fill="black",
        font=ImageFont.load_default(size=38),
        spacing=18,
    )
    png = BytesIO()
    image.save(png, format="PNG")
    request = Request(
        demo.API + "/ingestion/receipt",
        data=png.getvalue(),
        headers={"Authorization": "Bearer " + api.token, "Content-Type": "image/png"},
    )
    try:
        with urlopen(request, timeout=30) as response:
            (draft,) = json.load(response)["drafts"]
    except HTTPError as exc:
        pytest.fail(f"Receipt HTTP {exc.code}: {json.load(exc).get('detail')}")
    assert draft["source"] == "QWEN"
    assert draft["transaction_type"] == "expense"
    assert draft["amount"] == 40_000
    assert draft["occurred_on"] == "2026-10-12"
    assert draft["category"] == "Ăn uống"
