# Offline Vietnamese speech model

Android builds automatically copy verified local files or download missing
artifacts from the pinned GitHub Release. To pre-stage them manually, run
these commands from the repository root.

```powershell
python backend/scripts/download_asr_model.py
python frontend/scripts/prepare_voice_assets.py
```

For private repositories, authenticate with `gh auth login` and add
`--github-cli` to the download command. The scripts verify SHA256 before
installing/bundling files for Android. Model binaries stay ignored by Git.
See [team setup](../../../../docs/MODEL3_SETUP.md).
