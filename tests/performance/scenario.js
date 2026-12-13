import http from 'k6/http';
import { check, fail, sleep } from 'k6';

// Fixed Compose service names: this scenario must not target a real project.
const API = 'http://api:8000';
const AUTH = 'http://gateway:8000/auth/v1';

export const options = {
  scenarios: {
    baseline: { executor: 'constant-vus', vus: 5, duration: '30s' },
  },
  thresholds: {
    checks: ['rate==1'],
    http_req_failed: ['rate<0.01'],
    // Register per-endpoint metrics without imposing unapproved latency targets.
    'http_req_duration{name:transactions_list}': ['p(95)>=0'],
    'http_reqs{name:transactions_list}': ['count>=0'],
  },
};

export function setup() {
  if (!__ENV.TEST_ANON_KEY) fail('Missing disposable TEST_ANON_KEY');
  const email = `load-${Date.now()}-${Math.floor(Math.random() * 1e9)}@example.com`;
  const password = `Test-${Date.now()}-only!`;
  const headers = { apikey: __ENV.TEST_ANON_KEY, 'Content-Type': 'application/json' };
  const signup = http.post(`${AUTH}/signup`, JSON.stringify({ email, password }), { headers });
  if (signup.status !== 200) fail(`Disposable signup failed: HTTP ${signup.status}`);
  const login = http.post(`${AUTH}/token?grant_type=password`, JSON.stringify({ email, password }), { headers });
  if (login.status !== 200) fail(`Disposable login failed: HTTP ${login.status}`);
  const token = login.json('access_token');
  if (!token) fail('Disposable login returned no access token');
  return { token };
}

export default function (data) {
  const health = http.get(`${API}/health`, { tags: { name: 'health' } });
  check(health, { 'health responds 200': (r) => r.status === 200 });
  const transactions = http.get(`${API}/api/v1/transactions?limit=20`, {
    headers: { Authorization: `Bearer ${data.token}` },
    tags: { name: 'transactions_list' },
  });
  check(transactions, { 'transaction list responds 200': (r) => r.status === 200 });
  sleep(1);
}

// k6 includes setup_data in its default JSON export; never persist the JWT.
export function handleSummary(data) {
  delete data.setup_data;
  const summary = JSON.stringify(data, null, 2);
  return { '/results/summary.json': summary, stdout: `${summary}\n` };
}
