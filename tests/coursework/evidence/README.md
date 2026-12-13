# Backend test evidence — 13 December 2026

Baseline: Git commit `9a5021c` (`develop`), exported with `git archive` to a
temporary directory without either project `.env` file. The command used the
existing Windows `backend/.venv` interpreter and dependencies, and ran from
the exported `backend` directory:

```powershell
python -m coverage run --branch --source=app -m pytest tests -q --junitxml=coursework-backend.xml
python -m coverage json -o coursework-coverage.json
```

The copied [JUnit report](backend-junit.xml) records **3,183 passed**, zero
failures and zero skips. [Coverage JSON](backend-coverage.json) records:

- Statements: 4,411 / 4,805 = **91.80%**.
- Branches: 1,036 / 1,220 = **84.92%**.
- Combined statement-and-branch coverage.py metric: **90.41%**.

The denominator is importable Python under `backend/app`, excluding the 159
lines marked excluded by coverage.py. It does not include Flutter, SQL, Java,
scripts or external services; it is not a whole-system coverage figure. The
unit and in-process API tests use fakes where configured; this is not a run of
the separate Java/PostgreSQL integration or browser suites. Branch coverage
has not achieved 90%. The numbers are evidence for this particular revision
and run, not a guarantee for later changes or the user's modified worktree.

After adding `backend/tests/unit/test_community_repository.py`, the suite was
rerun in the same temporary checkout with that one test file copied in.
[JUnit](backend-junit-extended.xml): **3,190 passed**. The independent
[coverage report](backend-coverage-extended.json) shows 4,457/4,805 statements
(**92.76%**) and 1,051/1,220 branches (**86.15%**); the combined metric is
91.42%. This measurement includes the new uncommitted tests. Branch coverage
still falls short of 90%.

The largest remaining branch gaps in that run are transaction parsing (27),
community persistence (15), budget-plan persistence (14), API dependencies
(11), chat tools (11), and Places search (11). These counts prioritize risk
review; adding tests should verify meaningful behavior, not just hit lines.

## Flutter unit and widget tests

`flutter test --no-pub --coverage --reporter expanded` ran in a temporary
checkout of `9a5021c`, using a copy of the user's existing `pubspec.lock` and
`.dart_tool` dependency metadata: **285 passed**. The copied
[LCOV report](flutter-lcov.info) contains 8,354 covered of 10,183 measured
lines (**82.04%**). It has no branch counts and its denominator is the files
included in this LCOV report, not a guarantee that every Dart file was measured.
These are unit/widget tests with fakes, not a real backend or device E2E run.

The Flutter web bundle from the same temporary checkout also passed **7/7**
Selenium smoke cases on each of Chrome, Edge and Firefox; see the
[Chrome](selenium-chrome-junit.xml), [Edge](selenium-edge-junit.xml) and
[Firefox](selenium-firefox-junit.xml) reports and browser metadata in this
folder. This build deliberately uses
unreachable test service URLs, so it validates login screens and client-side
validation only, not authenticated transactions or a real backend.

The [OpenAPI operation inventory](openapi-operations.txt) records 66 method/path
combinations from this baseline. It is an inventory, not proof of test coverage;
dynamic resource paths and the separate Supabase Auth API need individual review.

## Isolated integration

On the same date, the repository's Compose stack created disposable Supabase
Auth/PostgREST/PostgreSQL and ran the Java REST Assured suite: **105 passed,
zero failures/errors/skips**. The [Failsafe summary](java-failsafe/failsafe-summary.xml)
and individual reports are retained in `java-failsafe/`. Database migrations
and SQL checks ran as part of stack startup. This is separate from the Python
coverage measurement above and does not establish frontend or load coverage.

The ordered Postman regression also ran against a fresh disposable stack using
TLS and a test-only account: **28 requests and 52 assertions, zero failed**.
The [Postman JUnit report](postman-junit.xml) contains the test results. It does
not cover all 66 OpenAPI operations or establish full 5xx coverage.

## Initial load baseline

The [k6 summary](k6-summary.json) is from the scenario in
`tests/performance`: one disposable user, five virtual users, 30 seconds,
one-second think time, and an initially empty transaction list. The read-only
transaction endpoint returned 135 successful responses, about **4.38 requests/s**,
with **180.72 ms p95**; all 270 health/transaction checks passed and there
were no failed HTTP requests among 272 requests including setup. The brief
focused pytest run overlapped the start of this load run, so it is not an
uncontended benchmark. This is an exploratory local result, not proof of a
production service level or capacity. CPU/RAM and database metrics were not
recorded, and larger datasets, writes, AI and higher concurrency remain untested.
