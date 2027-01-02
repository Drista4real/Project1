"""D8: transaction screens, one isolated wallet per case, with API and SQL evidence."""
import json
import os
import re
import subprocess
import time
from urllib.parse import urlsplit
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait

from tc15.ci import create_account
from tc15.test_tc15 import (FIND_SEMANTIC, READ_TEXT, enter_auth, enter_expense_field,
                           find, local, login_form, read, see, tap)

ROOT = Path(__file__).resolve().parents[3]
BAD = {'UI02-02': '0', 'UI02-03': '1,001', 'UI02-05': '-1', 'UI02-06': '10.000.000.000.000'}
CASES = ['UI02-01', *BAD, 'UI03-01', 'UI03-03', 'UI03-04', 'UI04-01', 'UI04-02', 'UI04-03']
ERROR = 'Nhập số tiền lớn hơn 0, ví dụ 45.000 hoặc 45.000,50'
# UI02-01: ordinary expenses use the primary wallet. Ignore hints like "Ví dụ".
WALLET_PICKER = re.compile(
    r'\b(?:Ví\s*/\s*Tài khoản|Ví chuyển|Ví nhận|Chọn ví|Chọn tài khoản)\b'
    r'|^\s*(?:Ví|Tài khoản)\s*\*?\s*$', re.I | re.M,
)
SQL = """
SELECT json_build_object(
  'wallet', a.id, 'balance', a.balance, 'count', count(t.id),
  'transactions', coalesce(json_agg(json_build_object(
      'id', t.id, 'amount', t.amount, 'description', t.raw_description, 'type', t.transaction_type
  ) ORDER BY t.id) FILTER (WHERE t.id IS NOT NULL), '[]'::json)
)
FROM public.accounts a LEFT JOIN public.transactions t ON t.account_id=a.id
WHERE a.id = {wallet}
GROUP BY a.id, a.balance;
"""


def snapshot(api, headers, wallet):
    """Keep only test wallet IDs and transaction fields needed for C9."""
    account, = read(api + '/accounts', headers)
    page = read(api + '/transactions', headers)
    rows = sorted(page['items'], key=lambda r: r['id'])
    assert account['id'] == wallet and account['name'] == 'TV4'
    assert all(t['account_id'] == wallet for t in rows)
    record = dict(wallet=wallet, balance=float(account['balance']), count=page['total'],
                  transactions=[dict(id=t['id'], amount=float(t['amount']),
                                     description=t['raw_description'], type=t['transaction_type'])
                                for t in rows])
    query = SQL.format(wallet=int(wallet))
    db = json.loads(subprocess.check_output(
        ['docker', 'compose', 'exec', '-T', 'db', 'psql', '-X', '-U', 'supabase_admin',
         '-d', 'postgres', '-v', 'ON_ERROR_STOP=1', '-Atc', query], cwd=ROOT, text=True))
    return {**record, 'sql': db, 'matches_db': record == db}


def transaction_posts(driver, endpoint):
    # Keep only a count. Chrome network events can include credentials and bodies.
    count = 0
    for entry in driver.get_log('performance'):
        event = json.loads(entry['message'])['message']
        if event['method'] == 'Network.requestWillBeSent':
            req = event['params']['request']
            if req['method'] == 'POST' and urlsplit(req['url']).path.rstrip('/') == urlsplit(endpoint).path:
                count += 1
    return count


def login(d, email, password):
    d.set_window_size(1440, 2200)
    login_form(d)
    enter_auth(d, 'auth-email', email)
    enter_auth(d, 'auth-password', password)
    ActionChains(d).send_keys(Keys.ENTER).perform()
    wait = WebDriverWait(d, 40)
    wait.until(lambda b: 'Bỏ qua' in b.execute_script(READ_TEXT))
    tap(d, 'Bỏ qua')
    wait.until(lambda b: 'Bỏ qua' not in b.execute_script(READ_TEXT)
               and b.execute_script(FIND_SEMANTIC, 'nav-ledger'))


@pytest.mark.parametrize('case', CASES)
def test_d8(case, request):
    env = os.environ
    assert env['GITHUB_ACTIONS'] == 'true' and env['COMPOSE_PROJECT_NAME'].startswith('d8-')
    api, auth, base = local('TV4_API') + '/api/v1', local('TV4_AUTH'), local('BROWSER_TEST_BASE_URL')
    assert base == 'http://127.0.0.1:5173' and env['BROWSER_TEST_NAME'] == 'chrome'
    out = Path(env['BROWSER_TEST_ARTIFACTS']) / case
    out.mkdir(parents=True)
    data = dict(app=env['GITHUB_SHA'], script=env['GITHUB_SHA'])
    assert read(base + '/d8.json', {}) == data
    data.update(case=case, step='provision', checks=[])
    email, password, wallet = create_account(env['TV4_ANON'])
    assert email.endswith('@example.test')
    data['wallet'] = wallet
    creds = read(auth + '/auth/v1/token?grant_type=password',
                 {'apikey': env['TV4_ANON'], 'Content-Type': 'application/json'},
                 {'email': email, 'password': password})
    headers = {'Authorization': 'Bearer ' + creds['access_token'], 'Content-Type': 'application/json'}
    tx = api + '/transactions'
    seeded = case.startswith('UI04') or case in ('UI03-03', 'UI03-04')
    two = case == 'UI03-04'
    d = None
    safe = False

    def photo(label):
        assert d.save_screenshot(str(out / (label + '.png')))

    def check(*labels):
        for label in labels:
            data['step'] = 'expect ' + label
            see(d, label)
            data['checks'].append(label)

    def capture():
        return snapshot(api, headers, wallet)

    try:
        data['step'] = 'seed'
        if seeded:
            saved = read(tx, headers, dict(account_id=wallet, transaction_type='expense',
                                            amount='60000', raw_description='Ăn trưa'))
            if two:
                read(tx, headers, dict(account_id=wallet, transaction_type='expense',
                                      amount='10000', raw_description='Cà phê'))
        before = data['before'] = capture()
        assert before['matches_db']
        assert (before['count'], before['balance']) == (
            (2, 30000) if two else (1, 40000) if seeded else (0, 100000))
        data['step'] = 'login'
        d = request.getfixturevalue('browser')
        login(d, email, password)
        safe = True
        data['step'] = 'open screen'
        d.get(base + ('/#/add-transaction' if case.startswith('UI02') else '/#/ledger'))
        d.refresh()
        if case.startswith('UI02'):
            check('Thêm giao dịch', 'Chi tiêu', 'Lưu giao dịch')
            if case == 'UI02-01':
                check('Ngày giao dịch', 'Danh mục', 'Nội dung')
                assert find(d, 'input,textarea', 'Số tiền').is_displayed()
                data['checks'].append('Số tiền')
                data['step'] = 'inspect expense form'
                data['wallet_field'] = bool(WALLET_PICKER.search(d.execute_script(READ_TEXT)))
                assert find(d, '[flt-tappable],[role=button],button', 'Lưu giao dịch').is_displayed()
            else:
                data['step'] = 'enter amount'
                enter_expense_field(d, 'Số tiền', BAD[case])
                data['amount_input'] = find(d, 'input,textarea', 'Số tiền').get_property('value')
                assert data['amount_input'] == BAD[case]
                photo('input')
                data['step'] = 'save invalid amount'
                d.get_log('performance')  # Discard traffic before the click.
                tap(d, 'Lưu giao dịch')
                # The field can already show ERROR before the click. Allow delayed writes.
                time.sleep(2)
                check(ERROR)
                data['transaction_posts'] = transaction_posts(d, tx)
                assert data['transaction_posts'] == 0, 'Invalid amount triggered a transaction POST'
        else:
            check('Sổ thu chi')
            if case == 'UI03-01':
                check('Tháng này chưa có giao dịch nào.')
                assert 'Ăn trưa' not in d.execute_script(READ_TEXT)
            elif case == 'UI03-03':
                check('Ăn trưa', 'Tháng này')
                tap(d, 'Tháng này')
                check('Tổng chi')
                value = read(api + '/overview', headers)['monthly_expense']
                data['monthly_expense'] = value
                assert Decimal(value) == 60000
                data['step'] = 'match total expense'
                text = re.sub(r'\s+', '', d.execute_script(READ_TEXT))
                data['total_display'] = text.split('Tổngchi')[-1][:22]
                assert re.search(r'Tổngchi[-−]60[.,]000₫', text)
            else:
                check('Ăn trưa')
                if two:
                    check('Cà phê')
                photo('ledger')
                data['step'] = 'open lunch row'
                tap(d, 'Ăn trưa')
                check('Chi tiết giao dịch', 'Ăn trưa', '60000.00 ₫')
                detail = read(tx + '/' + str(saved['id']), headers)
                assert detail['raw_description'] == 'Ăn trưa' and Decimal(detail['amount']) == 60000
                if case == 'UI04-01':
                    date = datetime.fromisoformat(detail['transaction_date']).astimezone()
                    category = (detail.get('categories') or {}).get('name', 'Chưa phân loại')
                    check('Loại: Chi tiêu', 'Danh mục: ' + category,
                          f'Ngày: {date.day}/{date.month}/{date.year}', 'Sửa giao dịch', 'Xóa giao dịch')
                elif case == 'UI04-02':
                    data['step'] = 'edit'
                    tap(d, 'Sửa giao dịch')
                    check('Lưu giao dịch', 'Sửa giao dịch')
                    enter_expense_field(d, 'Số tiền', '65000')
                    photo('edit')
                    data['step'] = 'save edit'
                    tap(d, 'Lưu giao dịch')
                    check('Chi tiết giao dịch', '65000.00 ₫', 'Ăn trưa')
                    updated = read(tx + '/' + str(saved['id']), headers)
                    assert Decimal(updated['amount']) == 65000 and updated['id'] == saved['id']
                elif case == 'UI04-03':
                    tap(d, 'Xóa giao dịch')
                    check('Xóa giao dịch?', 'Hủy')
                    photo('confirm')
                    data['step'] = 'cancel'
                    tap(d, 'Hủy')
                    WebDriverWait(d, 10).until(lambda b: 'Xóa giao dịch?' not in b.execute_script(READ_TEXT))
                    check('Chi tiết giao dịch', 'Ăn trưa', '60000.00 ₫')
        data['step'] = 'verify persistence'
        photo('result')
        after = data['after'] = capture()
        assert after['matches_db']
        if case == 'UI04-02':
            assert after['count'] == 1 and after['balance'] == 35000
            assert after['transactions'] == [dict(before['transactions'][0], amount=65000)]
        else:
            assert after == before
        if case == 'UI02-01':
            data['step'] = 'expect no wallet picker on the expense form'
            assert not data['wallet_field'], 'Unexpected wallet picker on expense form (UI02-01)'
            data['checks'].append('Không hiển thị bộ chọn ví')
        data['step'] = 'passed'
    finally:
        if safe and data['step'] != 'passed':
            if not (out/'result.png').exists():
                photo('observed')
        try:
            if 'before' in data and 'after' not in data:
                data['after'] = capture()
        finally:
            (out/'record.json').write_text(json.dumps(data, indent=2, ensure_ascii=False))
