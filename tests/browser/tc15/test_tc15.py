"""Run only on a disposable local stack."""

import json
import os
import re
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import pytest
from scenarios.test_smoke import FIND_SEMANTIC, READ_TEXT, element, login_form, see
from selenium.common.exceptions import StaleElementReferenceException
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support.ui import WebDriverWait


def local(key: str) -> str:
    """Require a local endpoint before using any test data."""
    url = os.getenv(key, "").rstrip("/")
    if not url:
        pytest.skip("Chưa có stack cách ly: " + key)
    u = urlparse(url)
    if (
        u.scheme != "http"
        or u.hostname != "127.0.0.1"
        or not u.port
        or u.port == 1
        or u.username
    ):
        raise ValueError("Local test endpoint required")
    return url


def read(url: str, headers: dict[str, str], body: dict[str, str] | None = None) -> Any:
    """Read a JSON response from the isolated stack."""
    req = Request(
        url, headers=headers, data=json.dumps(body).encode() if body else None
    )
    with urlopen(req, timeout=10) as r:
        return json.load(r)


def state(
    api: str, headers: dict[str, str], wallet: str, count: int, balance: int
) -> int | None:
    """Verify the complete fixture and return the unique transaction ID."""
    accounts = read(api + "/api/v1/accounts", headers)
    entries = read(api + "/api/v1/transactions", headers)
    assert len(accounts) == 1 and accounts[0]["name"] == wallet
    assert Decimal(str(accounts[0]["balance"])) == balance
    assert entries["total"] == len(entries["items"]) == count
    if count:
        t = entries["items"][0]
        assert t["transaction_type"] == "expense" and Decimal(str(t["amount"])) == 60000
        assert (
            t["account_id"] == accounts[0]["id"] and t["raw_description"] == "Ăn trưa"
        )
        return t["id"]
    return None


def find(driver: WebDriver, selector: str, token: str) -> WebElement:
    """Locate the rendered Flutter control by its accessible label."""
    # Read accessible Flutter elements, including open shadow roots.
    js = """const [selector,label]=arguments;
    function scan(root){
    for (const e of root.querySelectorAll(selector)){
      const t=['aria-label','placeholder','aria-description'].map(a=>e.getAttribute(a)||'');
      // Flutter may render a tappable row as a span with several merged lines.
      if(e.hasAttribute('flt-tappable') || e.getAttribute('role')==='button'
          || !e.querySelector('flt-semantics')) {
        t.push(e.textContent||'');
        for (const c of e.querySelectorAll('[aria-label]'))t.push(c.getAttribute('aria-label'));
      }
      if(label==='Ăn trưa' && e.hasAttribute('flt-tappable')
          && t.some(x=>x.includes(label)))return e;
      if (e.matches('input,textarea')) {
        t.push(e.closest('flt-semantics')?.getAttribute('aria-label')||'');
        if(t.some(x=>x.includes(label)))return e;
      }
      if(t.some(x=>x.split('\\n').some(line=>line.trim()===label)))return e;
    }
    for (const e of root.querySelectorAll('*')) if(e.shadowRoot){const m=scan(e.shadowRoot);if(m)return m;}
    return null;}return scan(document);"""
    return WebDriverWait(driver, 25).until(
        lambda d: d.execute_script(js, selector, token)
    )


def tap(driver: WebDriver, text: str) -> None:
    """Activate a visible control through WebDriver."""
    el = find(driver, "[flt-tappable],[role=button],button", text)
    driver.execute_script("arguments[0].scrollIntoView({block:'center'})", el)
    WebDriverWait(driver, 10).until(lambda _: el.is_displayed() and el.is_enabled())
    el.click()


def report_ui(driver: WebDriver, out: Path) -> None:
    # Record only known UI messages and field labels from the local test page.
    if (out / "04-restored.png").exists():
        return
    visible = driver.execute_script(READ_TEXT)
    markers = [
        "Bỏ qua", "Đăng nhập", "Chào mừng", "Nhập email", "Nhập mật khẩu",
        "Không thể kết nối", "không đúng", "không hợp lệ", "Thử lại",
        "Đang xử lý", "Không thể xác thực", "Kiểm tra URL", "Không tìm thấy",
        "đang giới hạn", "xác nhận tài khoản", "chưa thể tạo", "thử lại",
        "Đăng ký", "Sổ thu chi", "Chi tiêu", "Nội dung", "Số tiền",
        "Thêm giao dịch", "Lưu giao dịch", "Ăn trưa", "Xóa giao dịch",
        "Không thể lưu", "Chưa tải được", "Tháng này chưa có giao dịch",
    ]
    print("UI markers:", [m for m in markers if m in visible])
    print("Local resources:", driver.execute_script("""
        return performance.getEntriesByType('resource').filter(r => {
          const u = new URL(r.name);
          return u.hostname === '127.0.0.1' && /^\\/(api|auth)\\//.test(u.pathname);
        }).map(r=>[new URL(r.name).pathname, r.responseStatus]);
    """))
    print("Ledger tab:", bool(driver.execute_script(FIND_SEMANTIC, "nav-ledger")))
    for entry in driver.get_log("browser"):
        msg = entry["message"]
        codes = re.findall(r"ERR_[A-Z_]+|CORS|[45]\d\d \(", msg)
        if codes:
            print("Chrome:", codes)


def wait_frames(driver: WebDriver) -> None:
    """Let Flutter render two frames, so its pending input updates are applied."""
    driver.execute_async_script(
        "const done=arguments[0]; requestAnimationFrame(()=>requestAnimationFrame(()=>done(true)));"
    )


def enter_auth(driver: WebDriver, identifier: str, value: str) -> None:
    """Type until the complete value survives Flutter's own input updates.

    After focus, Flutter writes its (empty) editing state to the same input. On a
    slow runner that write lands after the keys and erases them, so waiting longer
    cannot help: let it finish first and type again if the text was still lost.
    """
    def type_and_check(d: WebDriver) -> bool:
        node = element(d, identifier)
        field = node if node.tag_name == "input" else node.find_element(By.CSS_SELECTOR, "input")
        if field.get_property("value") != value:
            field.click()
            wait_frames(d)
            field.send_keys(Keys.CONTROL, "a", Keys.NULL, value)
        wait_frames(d)
        return field.get_property("value") == value

    # Name only the field: the value may be a password.
    WebDriverWait(driver, 10, ignored_exceptions=(StaleElementReferenceException,)).until(
        type_and_check, message=f"Input not committed: {identifier}"
    )


def enter_expense_field(driver: WebDriver, label: str, expected: str) -> None:
    """Flutter may replace the editing node as the form finishes loading."""
    def type_and_check(d: WebDriver) -> bool:
        field = find(d, "input,textarea", label)
        if not field.is_enabled() or not field.is_displayed():
            return False
        if field.get_property("value") != expected:
            field.click()
            ActionChains(d).pause(0.3).perform()
            field.send_keys(Keys.CONTROL, "a", Keys.NULL, expected)
        # Read the value again after Flutter has rendered its next frame.
        wait_frames(d)
        return field.get_property("value") == expected

    WebDriverWait(driver, 10, ignored_exceptions=(StaleElementReferenceException,)).until(
        type_and_check, message=f"Input not committed: {label}"
    )


@pytest.mark.parametrize("attempt", [1, 2])
def test_tc15(attempt: int, request: pytest.FixtureRequest) -> None:
    """Add one expense, verify persistence after reload and restore the wallet."""
    api = local("TV4_API")
    auth = local("TV4_AUTH")
    base = local("BROWSER_TEST_BASE_URL")
    assert (
        base == "http://127.0.0.1:5173" and os.getenv("BROWSER_TEST_NAME") == "chrome"
    )
    marker = read(base + "/tv4-config.json", {})
    assert marker == {"api": api, "auth": auth, "scope": "tc15"}
    # Use an independent normal test login to read the wallet and ledger.
    second = attempt == 2 and (os.getenv("GITHUB_ACTIONS") == "true" or "TV4_EMAIL_2" in os.environ)
    email = os.environ["TV4_EMAIL_2" if second else "TV4_EMAIL"]
    password = os.environ["TV4_PASSWORD_2" if second else "TV4_PASSWORD"]
    if not email.endswith("@example.test"):
        raise ValueError("Local test account required")
    creds = read(
        auth + "/auth/v1/token?grant_type=password",
        {"apikey": os.environ["TV4_ANON"], "Content-Type": "application/json"},
        {"email": email, "password": password},
    )
    headers = {"Authorization": "Bearer " + creds["access_token"]}
    wallet = "TV4"
    state(api, headers, wallet, 0, 100000)
    driver = request.getfixturevalue("browser")
    out = Path(os.environ["BROWSER_TEST_ARTIFACTS"]) / f"run-{attempt}"
    out.mkdir(exist_ok=True, parents=True)

    def photo(n: str) -> None:
        """Store a screenshot in the current run directory."""
        assert driver.save_screenshot(str(out / f"{n}.png"))

    request.addfinalizer(lambda: report_ui(driver, out))
    driver.set_window_size(1440, 2200)
    (out / "state.log").write_text("0 100000\n", encoding="utf8")
    login_form(driver)

    enter_auth(driver, "auth-email", email)
    enter_auth(driver, "auth-password", password)
    # The password field's done action calls the same form validation as the button.
    ActionChains(driver).send_keys(Keys.ENTER).perform()
    # A new CI account has no plan and a clean Chrome profile. The ledger
    # tab appears briefly *before* the asynchronous first-login redirect.
    # Only a returning local fixture may already have dismissed the prompt.
    fresh_account = os.getenv("GITHUB_ACTIONS") == "true"
    WebDriverWait(driver, 40).until(
        lambda d: "Bỏ qua" in d.execute_script(READ_TEXT)
        or (not fresh_account and d.execute_script(FIND_SEMANTIC, "nav-ledger"))
    )
    if fresh_account or "Bỏ qua" in driver.execute_script(READ_TEXT):
        tap(driver, "Bỏ qua")
    WebDriverWait(driver, 40).until(
        lambda d: "Bỏ qua" not in d.execute_script(READ_TEXT)
        and d.execute_script(FIND_SEMANTIC, "nav-ledger")
    )
    photo("01-home")
    # Use a fresh route load so an asynchronous setup redirect cannot race the form.
    driver.get(base + "/#/add-transaction")
    driver.refresh()
    see(driver, "Thêm giao dịch")
    # Ordinary expenses use the primary account. state() checks its id and name.
    see(driver, "Chi tiêu")
    enter_expense_field(driver, "Số tiền", "60000")
    enter_expense_field(driver, "Nội dung", "Ăn trưa")
    assert find(driver, "input,textarea", "Số tiền").get_property("value") == "60000"
    tap(driver, "Lưu giao dịch")

    def verify(count: int, amount: int) -> int | None:
        """Wait until the account and ledger agree."""

        def check(_: WebDriver) -> tuple[bool, int | None] | bool:
            """Retry while the ledger or balance is being updated."""
            try:
                return (True, state(api, headers, wallet, count, amount))
            except AssertionError:
                return False

        result = WebDriverWait(driver, 20).until(check)[1]
        with (out / "state.log").open("a", encoding="utf8") as log:
            print(count, amount, file=log)
        return result

    created = verify(1, 40000)
    driver.get(base + "/#/ledger")
    see(driver, "Sổ thu chi")
    see(driver, "Ăn trưa")
    photo("02-saved")
    driver.refresh()
    see(driver, "Sổ thu chi")
    see(driver, "Ăn trưa")
    assert verify(1, 40000) == created
    photo("03-reload")
    tap(driver, "Ăn trưa")
    see(driver, "Chi tiết giao dịch")
    see(driver, "Ăn trưa")
    tap(driver, "Xóa giao dịch")
    see(driver, "Xóa giao dịch?")
    tap(driver, "Xóa")
    verify(0, 100000)
    see(driver, "Sổ thu chi")
    driver.refresh()
    see(driver, "Sổ thu chi")
    see(driver, "Tháng này chưa có giao dịch nào.")
    assert "Ăn trưa" not in driver.execute_script(READ_TEXT)
    verify(0, 100000)
    photo("04-restored")
