# LLM Gateway / release checklist (11 December 2026)

## Windows (Docker Desktop already installed)

1. Open a new PowerShell terminal. If Git is missing, install Git for Windows.
2. Clone the CURRENT GitHub `main` into a NEW folder (do not overwrite the working demo folder):

```powershell
cd C:\
git clone https://github.com/Hanaemy-star/model-gateway-LLM-backend.git LLM-Gateway-Submission
```

3. Extract `LLM_GATEWAY_TEACHER_FIX_2026-12-10.zip` into `C:\LLM-Gateway-Submission` with file replacement. It is an **overlay**; it does not contain any `.git` directory or your local SQLite databases.
4. Open `C:\LLM-Gateway-Submission\APPLY-AND-PUSH.cmd`. It will:
   - untrack local SQLite, key files, `.env`, `.local` and remove `PACKET_09_*` and `*.bak` from Git;
   - stage only the release patch and deletions;
   - validate CPU-ready Compose;
   - create isolated throwaway Redis in Docker, run `uv sync --locked --dev` on Python 3.12 and health mocks, then run `scripts/qa.sh` (full mypy + pytest coverage);
   - only if all checks pass: commit changes and push to GitHub `main`.
5. Confirm both GitHub Actions jobs (`tests-and-quality`, `docker-publish`) are green. Commit + push alone is not evidence that Docker Hub publishing succeeded.

## Do not remove personal data manually

- The script runs `git rm --cached` on tracked databases, leaving their local copies untouched. Docker named volumes are not changed.
- The ZIP does not contain `.env`, databases, tokens or local credentials.
- Historical commits may STILL contain databases: revoke/rotate affected API keys. For full removal from published history, plan a separate `git filter-repo` operation after backing up the repository and coordinating force-push. Do not attempt blind history rewrites before the deadline.

## Local verification commands (Linux, if desired)

```bash
uv sync --locked --dev
uv run --no-sync mypy --config-file mypy.ini gateway
bash scripts/qa.sh
docker compose config --quiet
docker compose up -d --build
```

## Notes

The default `compose.yaml` has no GPU requirement for Ollama. On NVIDIA machines opt in with `-f compose.gpu.yaml`; `START-WINDOWS-GPU.cmd` selects that override. CPU Windows one-click remains available.

The full `mypy` + integration suite requires locked dependencies and an available Redis/mock-health environment. This ZIP was prepared from the user-provided project archives; the live remote HEAD was not directly accessible during preparation, so the one-click script intentionally refuses to push if QA is red. Send the final errors rather than force-pushing a broken release.
