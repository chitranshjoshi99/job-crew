# Crew: Jobs-November

Agents:
- **scout** — cron `0 9,17 * * *` (local, daily). Finds new matching jobs → `scouted`. Chains to tailor when it has keepers.
- **tailor** — triggered by scout (or manually from the tracker). `scouted` → tailored resume + cover letter + answers → `ready`.
- **apply** — SUSPENDED 2026-11-08 (too slow and token-heavy; ATS autofill does it better). The user applies by hand and marks jobs (applied / stale / unsuitable) on the local page (`python3 agents/crew.py serve` → http://127.0.0.1:8765/, page = `agents/applied.html`), the Excel "Mark applied" column, or `python3 agents/crew.py set <slug> status=applied`. Skill parked in `agents/backups/apply-skill-suspended/`; `agents/apply.md` kept for revival.

## The tracker: `agents/jobs.db` via `agents/crew.py` (run `python3 agents/crew.py -h` for every command)
- One SQLite db holds every job ever seen, every run, and the ATS company watchlist. **Never edit it by hand or with raw SQL; always use crew.py.**
- Job status flow: `candidate` → `scouted` → `ready` → `applied`, or `skipped` (with a reason) from any step.
  The user's "Mark stale" button = `skipped` with reason exactly `stale: posting closed or paused` (closed/paused posting; never re-queue it).
  The user's "Mark unsuitable" button = `skipped` with reason `unsuitable[: <their why>]`. Never re-queue those; scout learns from them via `crew.py feedback`.
  Agents never write a reason starting with "unsuitable" themselves (it's the user's signal).
- A url can exist only once, so `add` on a known url is a harmless no-op ("dup"). Use `known <url|company>` to check before opening a job.
- `Jobs.xlsx` is generated (Pipeline, Applied, All jobs, Sources, Companies, Runs, one sheet per scout run). Never edit it; it's rewritten every run.
  Exception: the user fills the first column, "Mark applied", on Pipeline / All jobs. `report` reads those marks
  (and the hidden `id` column) from the old file before rewriting it, and sets those jobs to `applied`.

Other project files:
- `agents/base-resume.*` — the user's own resume, uploaded from the tracker page (git-ignored). Agents read it, never edit it.
- `jobs.py` — tailored content per job (only **tailor** edits it). `build.py` renders `resumes/*.pdf`, `Jobs.md`, and calls the xlsx report. Never change its layout.
- `agents/profile.md` — facts and standard answers about the candidate. The only source for form answers.
- `agents/jds/<slug>.md` — saved job descriptions. `agents/packets/<slug>.md` — screening answers. `cover-letters/<slug>-Chitransh-CoverLetter.md`.

## Run protocol (every agent, every run)
1. Lock (one per agent, so scout and tailor can run at the same time; they share only jobs.db, which is safe):
   if `agents/.lock-<agent>` exists and its mtime is under 45 minutes old, another run of YOU is active: stop.
   Otherwise write a timestamp to `agents/.lock-<agent>`. Ignore other agents' lock files.
2. `python3 agents/crew.py run start <agent>` → note the run id it prints; pass it as `--run <id>` wherever asked.
3. Do your job, recording every job decision through crew.py. Stay within the limits in your agent file.
4. `python3 agents/crew.py run end <id> "<what you did, counts> | <anything needing the user>"`.
5. `uv run --with openpyxl python agents/crew.py report` (refreshes Jobs.xlsx).
6. Delete `agents/.lock-<agent>` (also on failure: end the run with notes "FAILED: <why>" first).
7. If something needs the user, send a push notification (PushNotification tool, if available) with one line.

## Browser
Use Claude in Chrome (the user's logged-in Chrome). If its tools are missing or can't reach Chrome after one retry,
use the built-in browser (`mcp__Claude_Browser__*`) — job-site cookies are imported there. Note which one you used in the run notes.

## Hard rules
- Never submit, send, post, pay, accept terms, or delete. Prepare, then hand to the user.
- Never type passwords. If a site wants a login, stop and note "needs login: <site>".
- Never invent facts about the candidate. Unknowns → ask the user (on-demand) or put them in flags/run notes (scheduled).
- No messaging recruiters, connection requests, follows, or "I'm interested" clicks on LinkedIn.
