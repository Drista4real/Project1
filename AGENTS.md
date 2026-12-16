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

## Branches and commits

- `main` holds stable, production-ready code. Only merge `develop` into
  `main`. Never commit directly to `main`.
- `develop` is the integration branch. Merge completed work from
  `feature/*` or `defect/*` into `develop` through a pull request. Run
  integration tests on `develop` before merging it into `main`.
- Start new features on `feature/<short-description>` from `develop`,
  for example `feature/authentication`.
- Start bug fixes on `defect/<short-description>` from `develop`,
  for example `defect/login-bug`.
- Use these prefixes even when a tool defaults to `codex/`.

Write commit messages as `<type>: <short description>`. Choose the type
according to the change.

| Type | Use for |
| --- | --- |
| `feat` | New features |
| `fix` | Bug fixes |
| `docs` | Documentation |
| `refactor` | Code restructuring or optimization |
| `test` | New or updated tests |
| `chore` | Configuration, builds and CI |

Examples include `feat: implement JWT authentication` and
`fix: resolve token validation bug`.

## Agent skills

### Issue tracker

Track issues and specifications in GitHub Issues for `Drista4real/Project1`.
See `docs/agents/issue-tracker.md`.

### Domain docs

Use a single context: root `GLOSSARY.md` and `docs/adr/`.
See `docs/agents/domain.md`.
