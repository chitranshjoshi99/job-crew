# job-crew

A small crew of Claude agents that finds jobs, tailors a resume + cover letter for each, and a local tracker page to apply fast.

- **scout** (`agents/scout.md`) finds and scores postings, learning from the jobs you mark unsuitable.
- **tailor** (`agents/tailor.md`) writes per-job resume content (`jobs.py`), builds the PDFs (`build.py`) and a packet of screening answers.
- **apply** (`agents/apply.md`) fills forms from your profile and packets. It never submits.
- `agents/CREW.md` holds the shared rules; `agents/crew.py` is the SQLite store and CLI every agent goes through.

## Tracker page

```bash
python3 agents/crew.py serve
```

Open http://127.0.0.1:8765/. You can:

- Filter by date, score and years of experience, and select jobs to change them in bulk.
- Use **⚙ Scout settings** to set what scout looks for: experience range, levels, titles, locations and remote, minimum pay, how recent postings must be, minimum score, and what to skip. Settings are saved in `agents/settings.json`, which isn't committed. `crew.py ats` enforces levels, max years and remote in code; scout applies the rest.
- Mark jobs applied, stale or unsuitable. Your reason for "unsuitable" is what scout learns from.
- Copy profile fields from **Float**, a picture-in-picture mini tracker (Chrome/Edge).
- Drag files from **Job files**, a native macOS window (`agents/shelf.swift`, built on first use with the Xcode command line tools). It holds the open job's resume and cover letter so you can drag them straight into upload fields.

The server binds to localhost only.

## Setup

1. Copy `agents/profile.example.md` to `agents/profile.md` and fill it in.
   Then upload your resume with **Base resume** on the tracker page (PDF, DOCX, Markdown or text). Tailor treats it as the source of truth for your experience.
2. Run `python3 agents/crew.py selftest`.
3. Build the PDFs:

   ```bash
   DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib uv run --with weasyprint --with pypdf python build.py
   ```

`.gitignore` is an allowlist, so the following stay out of git:

- your profile
- `jobs.db`
- generated resumes and cover letters
- packets
- saved job descriptions
