## Running the app

For a normal run or demo, use the single **Kakeibo - VPS** profile in
VS Code or run `flutter run -d <android-device-id>` from `frontend/`.
Use the defaults in Flutter for the shared VPS API
(`https://kakeibozen.duckdns.org`) and Supabase Pro
(`wvzceuvziyeppmkrozqk`). No backend process or private .env file is needed.
See the first section of README.md for device setup.

Keep shared data separate from test fixtures. Use isolated services for
automated integration tests. Reserve `start-local.ps1`, `dev/local/` and
local Dart defines for explicitly requested local work. If the VPS API is slow
or unavailable, check `/health` and report the issue without switching
databases. A 503 from `/ready/ai` concerns Model 1 only.
See `deploy/vps/README.md` for deployment and rollback.

## Agent skills

### Issue tracker

Track issues and specifications in GitHub Issues for `Drista4real/Project1`.
See `docs/agents/issue-tracker.md`.

### Domain docs

Use a single context: root `GLOSSARY.md` and `docs/adr/`.
See `docs/agents/domain.md`.
