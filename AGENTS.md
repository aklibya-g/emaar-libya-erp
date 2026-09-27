# AGENTS.md — Mandatory rules for every session

## 1) Version bump on EVERY change (user requirement)
Any change to the system (templates, routes, CSS, models, SQL, JS…) MUST:

1. Read the current version from `VERSION` (repo root, single source of truth, e.g. `2.5`).
   Increment the MINOR step by one: `2.5` → `2.6` → `2.7` … (`2.9` → `2.10`).
   The topbar badge reads this file at request time (context processor `app_version` in
   `src/web/app.py`, displayed in `src/web/templates/layouts/base.html` `.strip-ver`) —
   no restart needed for the badge to update.
2. Append an entry to `VERSIONS.md` (Arabic): version, date (YYYY-MM-DD), what changed,
   why (user request), files touched, and how to revert it.
3. Stage only the files of THIS change, commit (English one-line message, matching repo
   style), then annotated tag:
   `git tag -a vX.Y -m "short summary"`.
   - Never bundle two logical changes into one commit.
   - Never push to GitHub unless the user explicitly asks.
4. Restart the server, open the affected page(s) in the browser, and give the user a
   concise Arabic report ending with: «محلي فقط ولم يُرفع للـ GitHub».

Do NOT commit: `backup/`, `design_backup/`, `data/server_*.txt` (all gitignored), and
avoid committing DB WAL/SHM unless they changed together with a DB-schema work.

## 2) Rollback (user may ask: «تراجع إلى vX.Y»)
Treat the rollback itself as a change → bump version, log it in `VERSIONS.md`, commit, tag.
- For versions **≥ v2.5**: `git log --oneline vX.Y..HEAD` to list the commits after the
  target, then `git revert <commit>` each one (or `git checkout vX.Y -- .` + commit).
- For **v2.1–v2.4** (no git snapshots — logged retroactively): follow the manual revert
  notes in `VERSIONS.md`.

## 3) Quick conventions
- Login: `admin` / `admin123`, port 5000, DB `data/emaar_erp.db`.
- Tests: write temp scripts in `C:\Users\ak_ly\AppData\Local\Temp\opencode\` (never inline
  `py -c` with Arabic). Bootstrap: `sys.path.insert(0, r'E:\EmarrCoSys')` + `...\src`,
  `create_app()`, `TESTING=True`, `WTF_CSRF_ENABLED=False`; print PASS/FAIL per check +
  `N/N PASSED`; exit code 0/1.
- Restart command:
  `Get-Process python* -EA SilentlyContinue | Stop-Process -Force -EA SilentlyContinue; Start-Sleep 1; Get-ChildItem -Recurse -Directory -Filter "__pycache__" E:\EmarrCoSys | Remove-Item -Recurse -Force -EA SilentlyContinue; Start-Process cmd.exe -ArgumentList "/c cd /d E:\EmarrCoSys && C:\windows\py.exe start_server.py" -WindowStyle Minimized; Start-Sleep 7`
  then verify `/auth/login` returns 200 and open the page with `Start-Process`.
- Arabic/RTL UI, Bootstrap 5 RTL, Bootstrap Icons; prefer the Edit tool over PowerShell
  string operations (Arabic/quoting breaks `Set-Content`).
- Git remote: `https://github.com/aklibya-g/emaar-libya-erp.git` (push only if asked).
