# Baseline performance test

This k6 scenario runs only on the disposable `tests/backend-e2e` Compose
network. It creates one throwaway user, then has five virtual users repeatedly
call `/health` and the authenticated transaction list for 30 seconds. The
test is a baseline, not a representative peak-load, stress, soak, AI or write
workload. The empty account does not measure large datasets or money integrity.

From `tests/backend-e2e` in PowerShell, with Docker Desktop running. The
generator overwrites `.env.ci`; first ensure that file does not exist or is
not in use by another test run:

```powershell
$env:E2E_LOCAL = 'true'
if (Test-Path .env.ci) { throw 'Existing .env.ci: preserve it and choose a clean checkout.' }
python docker/generate_env.py
New-Item -ItemType Directory -Force ../performance/results
docker compose --project-name project1-coursework --env-file .env.ci -f compose.yaml -f ../performance/compose.yaml up --detach --wait --wait-timeout 240 api
docker compose --project-name project1-coursework --env-file .env.ci -f compose.yaml -f ../performance/compose.yaml run --rm --no-deps performance
```

The console and `tests/performance/results/summary.json` report request
duration including p95, request rate and failures; k6 exits unsuccessfully if
checks or the illustrative <1% HTTP failure threshold fail. These are not
course-approved acceptance targets. Record machine, commit, concurrent users,
duration, dataset, results and resource limitations with the report. The
summary removes setup data containing the disposable token and can still contain
endpoint names, so review it before sharing. Do not claim a
pass or a production capacity without running it on the intended environment.

After saving evidence, stop only this disposable project and remove its test
volumes using `docker compose --project-name project1-coursework --env-file
.env.ci -f compose.yaml -f ../performance/compose.yaml down --volumes`; remove
`.env.ci` only if it was generated for this run and no other run needs it.
