"""Build the checked-out application and run D8 only on its disposable CI stack."""
import json
import os
import subprocess
import sys
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[3]
BROWSER = ROOT / 'tests/browser'
WEB = ROOT / 'frontend/build/d8-web'
OUT = BROWSER / 'artifacts/d8'


def main():
    env = os.environ
    assert env['GITHUB_ACTIONS'] == 'true'
    assert env['COMPOSE_PROJECT_NAME'].startswith('d8-')
    assert subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip() == env['GITHUB_SHA']
    assert env['TV4_API'] == 'http://127.0.0.1:18150'
    assert env['TV4_AUTH'] == 'http://127.0.0.1:18151'
    anon = next(s.split('=', 1)[1] for s in (ROOT/'tests/backend-e2e/.env.ci').read_text().splitlines()
                if s.startswith('TEST_ANON_KEY='))
    subprocess.run([
        'flutter', 'build', 'web', '--release', '--output=build/d8-web',
        '--no-pub', '--no-web-resources-cdn', '--dart-define=ENABLE_WEB_SEMANTICS=true',
        '--dart-define=API_BASE_URL=' + env['TV4_API'],
        '--dart-define=SUPABASE_URL=' + env['TV4_AUTH'],
        '--dart-define=SUPABASE_ANON_KEY=' + anon,
    ], cwd=ROOT/'frontend', check=True)
    OUT.mkdir(parents=True)
    (WEB/'d8.json').write_text(json.dumps({'app': env['GITHUB_SHA'], 'script': env['GITHUB_SHA']}))
    env.update(TV4_ANON=anon, D8_NETWORK_LOG='true', BROWSER_TEST_NAME='chrome', BROWSER_TEST_ARTIFACTS=str(OUT),
               BROWSER_TEST_BASE_URL='http://127.0.0.1:5173', SE_AVOID_STATS='true')
    with ThreadingHTTPServer(('127.0.0.1', 5173), partial(SimpleHTTPRequestHandler, directory=str(WEB))) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            result = subprocess.run([sys.executable, '-m', 'pytest', 'd8/test_d8.py', '-v',
                                     '--tb=short', '--show-capture=no', '--junitxml=' + str(OUT/'junit.xml')],
                                    cwd=BROWSER)
        finally:
            server.shutdown()
    cases = ET.parse(OUT/'junit.xml').findall('.//testcase')
    assert len(cases) == 11 and not any(c.find('skipped') is not None for c in cases)
    wallets = set()
    with (OUT/'results.log').open('w') as log:
        for case in cases:
            name = case.get('name').split('[')[-1].rstrip(']')
            file = OUT/name/'record.json'
            if not file.exists():
                print(name, 'missing evidence', file=log)
                continue
            record = json.loads(file.read_text())
            if 'wallet' in record:
                wallets.add(record['wallet'])
            line = (name, record['step'], record.get('before', {}).get('balance'),
                    record.get('after', {}).get('balance'), record['checks'])
            print(*line)
            print(*line, file=log)
            if result.returncode == 0:
                assert record['step'] == 'passed' and record['after'] and (OUT/name/'result.png').stat().st_size > 1000
    result.check_returncode()
    assert len(wallets) == 11


if __name__ == '__main__':
    main()
