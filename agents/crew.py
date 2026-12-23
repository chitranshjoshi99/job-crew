#!/usr/bin/env python3
"""Crew store: one SQLite db (agents/jobs.db) for runs, jobs and the ATS watchlist. Jobs.xlsx is generated from it.

  python3 agents/crew.py run start scout                 -> prints the new run id
  python3 agents/crew.py run end 7 "kept 5, skipped 9"
  python3 agents/crew.py ats --run 7                     -> pull ATS boards; new matches land as status=candidate
  python3 agents/crew.py add --run 7 --status scouted --company C --role R [--url U --slug S --location L
                             --posted YYYY-MM-DD --source linkedin --score 8 --why W --flags F --reason X]
  python3 agents/crew.py set <slug|url> status=ready flags="..." [field=value ...]
  python3 agents/crew.py list [status] [--run 7] [--limit 100] [--jd]
  python3 agents/crew.py show <slug|url>                 -> every field, incl. the saved JD
  python3 agents/crew.py known <url|company> ...         -> what the db already has for each
  python3 agents/crew.py company add "Name" <ats> <token>
  uv run --with openpyxl python agents/crew.py report    -> rewrites Jobs.xlsx
  python3 agents/crew.py serve [--port 8765]             -> local page + API to mark jobs applied / stale / unsuitable
  python3 agents/crew.py feedback [--limit 60]           -> jobs the user marked unsuitable + why (scout reads it first)
  python3 agents/crew.py selftest

Status flow: candidate -> scouted -> ready -> applied, or skipped from any step.
"""
import argparse
import html
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DB = HERE / "jobs.db"
XLSX = ROOT / "Jobs.xlsx"
STATUSES = ("candidate", "scouted", "ready", "applied", "skipped")
FIELDS = ("slug", "url", "company", "role", "location", "posted", "source", "score", "status",
          "why", "flags", "reason", "jd", "run_id", "applied_at")

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY, agent TEXT NOT NULL, started TEXT NOT NULL, finished TEXT, notes TEXT);
CREATE TABLE IF NOT EXISTS companies(name TEXT PRIMARY KEY, ats TEXT NOT NULL, token TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY,
  slug TEXT UNIQUE, url TEXT UNIQUE, company TEXT NOT NULL, role TEXT NOT NULL, location TEXT, posted TEXT,
  source TEXT, score INTEGER, status TEXT NOT NULL CHECK(status IN ('candidate','scouted','ready','applied','skipped')),
  why TEXT, flags TEXT, reason TEXT, jd TEXT,
  run_id INTEGER REFERENCES runs(id), found_at TEXT NOT NULL, updated_at TEXT NOT NULL, applied_at TEXT);
"""


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def db(path=None):
    con = sqlite3.connect(path or DB, timeout=30)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def find(con, key):
    """key: slug or url, or an int row id (some jobs have neither slug nor url)."""
    if isinstance(key, int):
        return con.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone()
    return con.execute("SELECT * FROM jobs WHERE slug=? OR url=?", (key, key)).fetchone()


def add(con, **f):
    """Insert a job. Returns False if its url is already known (never overwrites)."""
    f = {k: v for k, v in f.items() if v not in (None, "")}
    if f.get("status") not in STATUSES:
        raise SystemExit(f"bad status: {f.get('status')}")
    f.setdefault("found_at", now())
    f["updated_at"] = now()
    with con:
        cur = con.execute(f"INSERT INTO jobs({','.join(f)}) VALUES({','.join('?' * len(f))}) ON CONFLICT(url) DO NOTHING",
                          tuple(f.values()))
    return cur.rowcount == 1


def set_fields(con, key, **f):
    row = find(con, key)
    if not row:
        raise SystemExit(f"not found: {key}")
    bad = set(f) - set(FIELDS)
    if bad:
        raise SystemExit(f"unknown fields: {', '.join(sorted(bad))}")
    if "status" in f and f["status"] not in STATUSES:
        raise SystemExit(f"bad status: {f['status']}")
    if f.get("status") == "applied":
        f.setdefault("applied_at", now()[:10])
    f["updated_at"] = now()
    with con:
        con.execute(f"UPDATE jobs SET {','.join(k + '=?' for k in f)} WHERE id=?", (*f.values(), row["id"]))


def run_start(con, agent):
    with con:
        return con.execute("INSERT INTO runs(agent, started) VALUES(?,?)", (agent, now())).lastrowid


def run_end(con, run_id, notes):
    with con:
        con.execute("UPDATE runs SET finished=?, notes=? WHERE id=?", (now(), notes, run_id))


# ------------------------------------------------------------------ ATS boards
TITLE_OK = re.compile(r"front[\s-]?end|frontend|\bui\b|web (developer|engineer)|react|vue|full[\s-]?stack|javascript|typescript", re.I)
TITLE_BAD = re.compile(r"android|ios\b|qa\b|test|sdet|designer|java\b|\.net|angular|backend|back[\s-]end|devops|\bsre\b", re.I)
# title words that reveal a level; a title naming a level the user didn't allow in settings is dropped ("mid" has no marker)
LEVEL_RE = {
    "junior": re.compile(r"intern|junior|graduate|associate|entry|\bsde[\s-]?(1|i)\b|engineer[\s-](1|i)\b", re.I),
    "senior": re.compile(r"\bsenior\b|\bsr\b\.?", re.I),
    "lead": re.compile(r"\blead\b", re.I),
    "staff": re.compile(r"\bstaff\b", re.I),
    "principal": re.compile(r"principal|architect|distinguished", re.I),
    "manager": re.compile(r"head of|director|manager|\bvp\b", re.I),
}
LEVELS = ("junior", "mid", "senior", "lead", "staff", "principal", "manager")

# ------------------------------------------------------------------ search settings (tracker page ⚙ → agents/settings.json)
SETTINGS_FILE = HERE / "settings.json"  # git-ignored: personal
# every field optional: None / "" / [] = not set = no limit, scout searches wide with its default queries
SETTINGS_DEFAULT = {"min_years": None, "max_years": None, "levels": [], "titles": "", "locations": "",
                    "remote": True, "min_pay_lpa": None, "max_age_days": None, "min_score": None, "skip": "",
                    "stack_keywords": "", "searches": [], "following": []}
SETTINGS_INT = {"min_years": (0, 40), "max_years": (0, 40), "min_pay_lpa": (0, 1000), "max_age_days": (1, 60), "min_score": (1, 10)}


def settings_check(body, current):
    """Validated settings from a partial update over current (unknown keys refused), else (None, error)."""
    s = {**current, **body}
    if set(body) - set(SETTINGS_DEFAULT):
        return None, f"unknown settings: {', '.join(sorted(set(body) - set(SETTINGS_DEFAULT)))}"
    for k, (lo, hi) in SETTINGS_INT.items():
        if s[k] is not None and (type(s[k]) is not int or not lo <= s[k] <= hi):
            return None, f"{k} must be empty or a whole number {lo}–{hi}"
    if None not in (s["min_years"], s["max_years"]) and s["min_years"] > s["max_years"]:
        return None, "min years can't be above max years"
    if not isinstance(s["levels"], list) or set(s["levels"]) - set(LEVELS):
        return None, f"levels must be a list from {', '.join(LEVELS)}"
    if type(s["remote"]) is not bool:
        return None, "remote must be true or false"
    for k in ("titles", "locations", "skip", "stack_keywords"):
        if not isinstance(s[k], str) or len(s[k]) > 1000:
            return None, f"{k} must be text under 1000 characters"
    if not isinstance(s["searches"], list) or len(s["searches"]) > 50:
        return None, "searches must be a list of up to 50 entries"
    cleaned = []
    for i, entry in enumerate(s["searches"]):
        if not isinstance(entry, dict) or "url" not in entry:
            return None, f"searches[{i}] must have a url"
        url = str(entry["url"]).strip()
        if not url:
            continue
        label = str(entry.get("label", "")).strip()
        platform = str(entry.get("platform", "")).strip() or _detect_platform(url)
        cleaned.append({"url": url, "label": label, "platform": platform})
    s["searches"] = cleaned
    if not isinstance(s["following"], list) or len(s["following"]) > 30:
        return None, "following must be a list of up to 30 LinkedIn profiles"
    people = []
    for url in s["following"]:
        m = PROFILE_RE.fullmatch(url.strip()) if isinstance(url, str) else None
        if not m:
            return None, f"not a LinkedIn profile url (linkedin.com/in/...): {str(url)[:100]}"
        people.append(f"https://www.linkedin.com/in/{m[1]}/")
    s["following"] = list(dict.fromkeys(people))
    s["levels"] = [lv for lv in LEVELS if lv in s["levels"]]
    return s, None


# people whose LinkedIn posts scout reads; any pasted form is stored as https://www.linkedin.com/in/<handle>/
PROFILE_RE = re.compile(r"(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/in/([\w%-]+)(?:[/?#]\S*)?", re.I)

SEARCH_PLATFORMS = [
    ("linkedin.com", "linkedin"), ("naukri.com", "naukri"), ("indeed.com", "indeed"),
    ("wellfound.com", "wellfound"), ("instahyre.com", "instahyre"), ("hirist.com", "hirist"),
    ("cutshort.io", "cutshort"), ("workatastartup.com", "yc"), ("remoteok.com", "remoteok"),
    ("remotive.com", "remotive"), ("arc.dev", "arc"), ("workingnomads.com", "workingnomads"),
    ("onlyfrontendjobs.com", "onlyfrontendjobs"), ("greenhouse.io", "greenhouse"),
    ("lever.co", "lever"), ("ashbyhq.com", "ashby"), ("google.com", "google"),
    ("bamboohr.com", "bamboohr"), ("rippling.com", "rippling"), ("recruitee.com", "recruitee"),
    ("jazzhr.com", "jazzhr"), ("smartrecruiters.com", "smartrecruiters"), ("workable.com", "workable"),
]


def _detect_platform(url):
    for domain, name in SEARCH_PLATFORMS:
        if domain in url:
            return name
    return ""


def load_settings(path=None):
    path = path or SETTINGS_FILE
    try:
        saved = json.loads(path.read_text())
    except (OSError, ValueError):
        saved = {}
    return {**SETTINGS_DEFAULT, **{k: v for k, v in saved.items() if k in SETTINGS_DEFAULT}}


def save_settings(body, path=None):
    """Returns (http code, body)."""
    if not isinstance(body, dict):
        return 400, {"error": "send a JSON object"}
    path = path or SETTINGS_FILE
    s, err = settings_check(body, load_settings(path))
    if err:
        return 400, {"error": err}
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".settings-")
    with os.fdopen(fd, "w") as fh:
        json.dump(s, fh, indent=2)
    os.replace(tmp, path)
    return 200, s


def settings_text(s):
    """What scout reads (`crew.py settings`). 'not set' = no limit there: search wide with the default queries."""
    lo, hi = s["min_years"], s["max_years"]
    years = ("not set" if lo is None and hi is None else
             f"{lo or 0}–{hi if hi is not None else 'any'} yrs" + (f" (skip jobs whose minimum ask is above {hi})" if hi is not None else ""))
    off = [lv for lv in LEVELS if lv not in s["levels"]]
    lines = [
        f"Experience: {years}",
        f"Levels allowed: {', '.join(s['levels']) + ' (skip any other: ' + ', '.join(off) + ')' if s['levels'] and off else 'not set (any level)'}",
        f"Titles to search: {s['titles'] or 'not set (default queries)'}",
        f"Locations: {s['locations'] or 'not set (any)'}{'' if s['remote'] else ' (no remote)'}",
        f"Minimum pay: {str(s['min_pay_lpa']) + ' LPA where stated' if s['min_pay_lpa'] else 'not set'}",
        f"Posted within: {str(s['max_age_days']) + ' days' if s['max_age_days'] else 'not set (default windows)'}",
        f"Keep score: {str(s['min_score']) + '+' if s['min_score'] else 'not set (default 5+)'}",
        f"Skip: {s['skip'] or 'not set'}",
        f"Stack keywords: {s['stack_keywords'] or 'not set (derived from titles)'}",
    ]
    if s.get("searches"):
        lines.append(f"Saved searches ({len(s['searches'])}):")
        for i, sr in enumerate(s["searches"], 1):
            lbl = sr.get("label") or sr.get("platform") or "search"
            lines.append(f"  {i}. [{lbl}] {sr['url']}")
    else:
        lines.append("Saved searches: none (scout will build URLs from titles + locations above)")
    if s["following"]:
        lines.append(f"Following ({len(s['following'])} people, read their recent posts for jobs):")
        lines += [f"  {i}. {url}recent-activity/all/" for i, url in enumerate(s["following"], 1)]
    else:
        lines.append("Following: nobody")
    return "\n".join(lines)
INDIA = re.compile(r"india|bengaluru|bangalore|gurugram|gurgaon|noida|delhi|ncr|hyderabad|pune|mumbai|chennai", re.I)
REMOTE = re.compile(r"remote|anywhere|apac|asia", re.I)
# ponytail: remote counts only if no foreign geography is named; extend this list when a leak shows up
FOREIGN = re.compile(r"united states|\busa?\b|canada|united kingdom|\buk\b|europe|emea|latam|north america|americas|brazil|mexico|"
                     r"germany|poland|spain|ireland|netherlands|france|san francisco|new york|seattle|austin|london|berlin|toronto|"
                     r"singapore|australia|japan|tokyo|philippines|vietnam|indonesia", re.I)


def wanted(title, location, jd="", s=SETTINGS_DEFAULT):
    """ATS pre-filter. Enforces settings' levels, max years and remote switch; scout judges the rest from the JD.
    ponytail: locations stay this India regex, settings' location list is applied by scout; parse it here if ATS leaks."""
    remote_ok = s["remote"] and REMOTE.search(location) and not FOREIGN.search(location)
    if not (INDIA.search(location) or remote_ok):
        return False
    if not TITLE_OK.search(title) or TITLE_BAD.search(title):
        return False
    if s["levels"] and any(rx.search(title) for lv, rx in LEVEL_RE.items() if lv not in s["levels"]):
        return False
    asks = yoe(jd)
    return not (asks and s["max_years"] is not None and asks > s["max_years"])


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "job-scout/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def strip_html(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


def fetch(ats, token):
    """Return list of dicts: title, location, url, description."""
    if ats == "greenhouse":
        d = get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true")
        return [dict(title=j["title"], location=j.get("location", {}).get("name", ""), url=j["absolute_url"],
                     description=strip_html(html.unescape(j.get("content", "")))) for j in d.get("jobs", [])]
    if ats == "lever":
        d = get(f"https://api.lever.co/v0/postings/{token}?mode=json")
        return [dict(title=j["text"], location=" / ".join([j.get("categories", {}).get("location", "")] + j.get("categories", {}).get("allLocations", [])),
                     url=j["hostedUrl"], description=j.get("descriptionPlain", "") + " " + " ".join(
                         strip_html(l.get("content", "")) for l in j.get("lists", []))) for j in d]
    if ats == "ashby":
        d = get(f"https://api.ashbyhq.com/posting-api/job-board/{token}")
        return [dict(title=j["title"], location=" / ".join([j.get("location", "")] + [s.get("location", "") for s in j.get("secondaryLocations", [])])
                     + (" remote" if j.get("isRemote") else ""), url=j["jobUrl"], description=j.get("descriptionPlain", "")) for j in d.get("jobs", [])]
    if ats == "smartrecruiters":
        d = get(f"https://api.smartrecruiters.com/v1/companies/{token}/postings?country=in&limit=100")
        return [dict(title=j["name"], location=j.get("location", {}).get("fullLocation", "") + (" remote" if j.get("location", {}).get("remote") else ""),
                     url=f"https://jobs.smartrecruiters.com/{token}/{j['id']}", description="") for j in d.get("content", [])]
    raise ValueError(ats)


def resolve(row):
    name, ats, token = row
    if ats == "none":
        return row, []
    tries = ["greenhouse", "lever", "ashby", "smartrecruiters"] if ats == "?" else [ats]
    for a in tries:
        last_err = None
        for attempt in range(2):  # ponytail: one retry, transient 5xx/timeouts were marking boards BROKEN
            try:
                jobs = fetch(a, token)
                if jobs or ats != "?":
                    return (name, a, token), jobs
                break
            except Exception as e:
                last_err = e
                if attempt == 0:
                    time.sleep(2)
        if last_err and ats == "?":
            continue
    return (name, "none" if ats == "?" else ats.split()[0] + " (BROKEN)", token), []


def pull_ats(con, run_id):
    rows = [tuple(r) for r in con.execute("SELECT name, ats, token FROM companies")]
    with ThreadPoolExecutor(12) as pool:
        results = list(pool.map(resolve, rows))
    with con:
        con.executemany("UPDATE companies SET ats=? WHERE name=?", [(a, n) for (n, a, _), _ in results])
    new, s = [], load_settings()
    for (name, ats, _), jobs in results:
        for j in jobs:
            if wanted(j["title"], j["location"], j["description"], s) and add(
                    con, url=j["url"], company=name, role=j["title"].strip(), location=j["location"], source=f"ats:{ats}",
                    status="candidate", jd=j["description"][:8000], run_id=run_id):
                new.append(f"- {name} | {j['title'].strip()} | {j['location']} | {j['url']}")
    live = sum(1 for (_, a, _), _ in results if a != "none" and "BROKEN" not in a)
    print(f"boards live {live}/{len(rows)}, new candidates {len(new)}")
    broken = [n for (n, a, _), _ in results if "BROKEN" in a]
    if broken:
        print("BROKEN tokens (fix with `company add`):", ", ".join(broken))
    print("\n".join(new))


# ------------------------------------------------------------------ Excel report
def sync_jobs_py(con):
    """jobs.py entries made by hand (no db row yet) enter the pipeline as ready."""
    sys.path.insert(0, str(ROOT))
    from jobs import JOBS
    for j in JOBS:
        if not find(con, j["slug"]):
            add(con, slug=j["slug"], url=j["url"], company=j["company"], role=j["role"], location=j["location"],
                posted=j["posted"], why=j["why"], source="manual", status="ready")


def cover_letter(slug):
    for p in (ROOT / "cover-letters" / f"{slug}-Chitransh-CoverLetter.pdf", ROOT / "cover-letters" / f"{slug}-Chitransh-CoverLetter.md"):
        if p.exists():
            return str(p.relative_to(ROOT))


def job_files(slug):
    """{"Resume"|"Cover letter"|"Packet": path relative to ROOT} for the files that exist."""
    if not slug:
        return {}
    out = {}
    resume = ROOT / "resumes" / f"{slug}-Chitransh-Resume.pdf"
    packet = HERE / "packets" / f"{slug}.md"
    if resume.exists():
        out["Resume"] = f"resumes/{resume.name}"
    if cover_letter(slug):
        out["Cover letter"] = cover_letter(slug)
    if packet.exists():
        out["Packet"] = f"agents/packets/{packet.name}"
    return out


MARK = "Mark applied"


def harvest_marks(con, path=XLSX):
    """Rows the user filled in the "Mark applied" column of the old Jobs.xlsx become status=applied."""
    from openpyxl import load_workbook
    if not path.exists():
        return
    try:
        wb = load_workbook(path, read_only=True)
    except Exception as e:  # unreadable/corrupt file: report still rebuilds, marks in it are lost
        print(f"could not read {path.name} for marks: {e}")
        return
    ids = set()
    for ws in wb.worksheets:
        rows = ws.iter_rows(values_only=True)
        head = list(next(rows, None) or [])
        if not head or head[0] != MARK or "id" not in head:
            continue
        k = head.index("id")
        for r in rows:
            v = r[0] if r else None
            if v is not None and str(v).strip().lower() not in ("", "no", "false", "0") and len(r) > k and r[k] is not None:
                ids.add(int(r[k]))
    wb.close()
    marked = []
    for i in ids:
        j = find(con, i)
        if j and j["status"] != "applied":
            set_fields(con, i, status="applied")
            marked.append(f"{j['company']} | {j['role']}")
    if marked:
        print(f"marked applied from {path.name}: " + "; ".join(marked))


def report(con=None):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    con = con or db()
    harvest_marks(con)
    sync_jobs_py(con)
    q = lambda sql, *a: con.execute(sql, a).fetchall()
    order = "ORDER BY score IS NULL, score DESC, found_at DESC"
    wb = Workbook()
    wb.remove(wb.active)

    def sheet(title, head, widths, rows, ids=None):
        """rows: list of lists; a cell may be (text, link). ids (job ids per row) adds a "Mark applied"
        column the user can fill in Excel, plus a hidden id column; harvest_marks reads them next report."""
        if ids is not None:
            head, widths = [MARK, *head, "id"], [9, *widths, 6]
            rows = [["", *row, i] for row, i in zip(rows, ids)]
        ws = wb.create_sheet(title[:31])
        ws.append(head)
        for c in ws[1]:
            c.font = Font(name="Arial", bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="1F3864")
        for r, row in enumerate(rows, start=2):
            for col, v in enumerate(row, start=1):
                cell = ws.cell(r, col)
                if isinstance(v, tuple):
                    cell.value, link = v
                    if link:
                        cell.hyperlink = link
                        cell.font = Font(name="Arial", color="1155CC", underline="single")
                else:
                    cell.value = v
                    cell.font = Font(name="Arial")
                cell.alignment = Alignment(vertical="top", wrap_text=True)
        for i, w in enumerate(widths):
            ws.column_dimensions[chr(65 + i)].width = w
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        if ids is not None:
            ws.column_dimensions[chr(64 + len(head))].hidden = True
            if rows:
                dv = DataValidation(type="list", formula1='"Yes"', allow_blank=True)
                ws.add_data_validation(dv)
                dv.add(f"A2:A{len(rows) + 1}")

    def files(j):
        f = job_files(j["slug"])
        return [(k, f[k]) if k in f else "" for k in ("Resume", "Cover letter", "Packet")]

    link = lambda j: ("Open", j["url"]) if j["url"] else ""

    rows = q(f"SELECT * FROM jobs WHERE status IN ('ready','scouted') ORDER BY status='scouted', score IS NULL, score DESC, found_at DESC")
    sheet("Pipeline", ["Status", "Score", "Company", "Role", "Location", "Posted", "Source", "Why / flags", "Job", "Resume", "Cover letter", "Packet"],
          [9, 7, 24, 40, 24, 11, 14, 70, 8, 9, 12, 9],
          [[j["status"], j["score"], j["company"], j["role"], j["location"], j["posted"], j["source"],
            " · ".join(x for x in (j["why"], j["flags"]) if x), link(j), *files(j)] for j in rows],
          ids=[j["id"] for j in rows])

    rows = q("SELECT * FROM jobs WHERE status='applied' ORDER BY applied_at IS NULL, applied_at DESC, posted DESC")
    sheet("Applied", ["Applied", "Company", "Role", "Location", "Posted", "Source", "Notes", "Job", "Resume", "Cover letter"],
          [11, 24, 40, 24, 11, 14, 50, 8, 9, 12],
          [[j["applied_at"], j["company"], j["role"], j["location"], j["posted"], j["source"], j["flags"], link(j), *files(j)[:2]] for j in rows])

    rows = q(f"SELECT * FROM jobs {order}")
    sheet("All jobs", ["Run", "Found", "Status", "Score", "Company", "Role", "Location", "Source", "Why / reason", "Job"],
          [6, 16, 10, 7, 24, 40, 24, 14, 70, 8],
          [[j["run_id"], j["found_at"], j["status"], j["score"], j["company"], j["role"], j["location"], j["source"],
            j["reason"] if j["status"] == "skipped" else j["why"], link(j)] for j in rows],
          ids=[j["id"] for j in rows])

    rows = q("""SELECT COALESCE(source,'?') s, COUNT(*) found,
                SUM(status IN ('scouted','ready','applied')) kept, SUM(status='ready') ready,
                SUM(status='applied') applied, SUM(status='skipped') skipped, SUM(status='candidate') pending
                FROM jobs GROUP BY s ORDER BY applied DESC, kept DESC""")
    sheet("Sources", ["Source", "Found", "Kept", "Ready", "Applied", "Skipped", "Unreviewed"], [22, 8, 8, 8, 8, 8, 11],
          [list(r) for r in rows])

    rows = q("""SELECT c.name, c.ats, c.token, COUNT(j.id) n FROM companies c
                LEFT JOIN jobs j ON j.company = c.name GROUP BY c.name ORDER BY c.ats='none', c.name""")
    sheet("Companies", ["Company", "ATS", "Token", "Jobs found"], [26, 18, 20, 11], [list(r) for r in rows])

    runs = q("SELECT * FROM runs ORDER BY id DESC")
    sheet("Runs", ["Run", "Agent", "Started", "Finished", "Notes"], [6, 10, 16, 16, 100],
          [[r["id"], r["agent"], r["started"], r["finished"], r["notes"]] for r in runs])

    # ponytail: one sheet per scout run, newest 20 only; "All jobs" (filter by Run) covers older runs
    for r in [r for r in runs if r["agent"] == "scout"][:20]:
        rows = q(f"SELECT * FROM jobs WHERE run_id=? {order}", r["id"])
        sheet(f"Run {r['id']} {r['started'][5:].replace(':', '')}",
              ["Status", "Score", "Company", "Role", "Location", "Source", "Why / reason", "Job"],
              [10, 7, 24, 40, 24, 14, 70, 8],
              [[j["status"], j["score"], j["company"], j["role"], j["location"], j["source"],
                j["reason"] if j["status"] == "skipped" else j["why"], link(j)] for j in rows],
              ids=[j["id"] for j in rows])

    fd, tmp = tempfile.mkstemp(dir=ROOT, suffix=".xlsx")
    os.close(fd)
    wb.save(tmp)
    os.replace(tmp, XLSX)  # atomic: a crash never leaves a half-written Jobs.xlsx
    print(f"{XLSX.name} written: {len(wb.sheetnames)} sheets")


# ------------------------------------------------------------------ Web page (agents/applied.html)
API_FIELDS = "id, slug, url, company, role, location, posted, source, score, status, why, flags, reason, applied_at, found_at"
SHARED_DIRS = (ROOT / "resumes", ROOT / "cover-letters", HERE / "packets")
# ponytail: "stale" is skipped + exactly this reason (status CHECK constraint stays as is); the page matches it exactly
STALE = "stale: posting closed or paused"
# "unsuitable" = skipped + reason starting with this; the rest is the user's own why. `feedback` feeds them to scout.
UNSUITABLE = "unsuitable"


def feedback(con, limit=60):
    """Jobs the user marked unsuitable on the page, newest first: scout's Targeting corrections."""
    return con.execute("SELECT * FROM jobs WHERE status='skipped' AND reason LIKE ? ORDER BY id DESC LIMIT ?",
                       (UNSUITABLE + "%", limit)).fetchall()


# "5+ years", "4-6 yrs", "5 to 8 years", "3 years of experience"; bare "10 years" (company age etc.) needs "exp" right after.
YOE = re.compile(r"(\d{1,2})\s*(\+|plus)?\s*(?:(?:-|–|—|to)\s*(\d{1,2})\s*\+?\s*)?(?:years?|yrs?)\b(?=(.{0,40}))", re.I | re.S)


def yoe(*texts):
    """Years of experience a JD asks for: the largest lower bound (so '2+ yrs React, 5+ overall' -> 5), or None."""
    # ponytail: regex heuristic, ~80% coverage on saved JDs; an explicit yoe column filled by scout if it needs to be exact
    vals = [int(m[1]) for m in YOE.finditer(" ".join(t or "" for t in texts))
            if 1 <= int(m[1]) <= 15 and (m[2] or m[3] or re.search(r"exp", m[4], re.I))]
    return max(vals) if vals else None


def api_job(r):
    """One job for the page: db row (API_FIELDS + jd) -> dict with files and parsed yoe, without the bulky jd."""
    jd_file = HERE / "jds" / f"{r['slug']}.md"
    saved = jd_file.read_text(errors="replace") if r["slug"] and jd_file.is_file() else ""
    return {**{k: r[k] for k in r.keys() if k != "jd"}, "files": job_files(r["slug"]), "yoe": yoe(r["jd"], saved, r["flags"])}


def api_jobs(con):
    rows = con.execute(f"SELECT {API_FIELDS}, jd FROM jobs ORDER BY score IS NULL, score DESC, found_at DESC").fetchall()
    return [api_job(r) for r in rows]


def shared_file(rel):
    """Absolute path of a resume / cover letter / packet the page may read or reveal, else None (blocks ../ escapes)."""
    f = (ROOT / rel.lstrip("/")).resolve()
    return f if f.is_file() and any(f.is_relative_to(d) for d in SHARED_DIRS) else None


def profile_me(path=HERE / "profile.md"):
    """What the page copies into application forms, from profile.md '- Key: value' lines:
    links (LinkedIn/GitHub/Portfolio) and form fields split the way forms ask (first/last name, phone code/number, CTC digits)."""
    text = path.read_text() if path.is_file() else ""
    val = dict(re.findall(r"^- ([^:\n]+): (.+)$", text, re.M))
    links = [{"name": n, "url": val[n].strip()} for n in ("LinkedIn", "GitHub", "Portfolio") if n in val]
    first, _, last = val.get("Name", "").strip().rpartition(" ")
    phone = re.match(r"\s*(\+\d{1,3})?\s*(.*)", val.get("Phone", ""))
    ctc = lambda k: re.sub(r"\D", "", val.get(k, "").split("(")[0])  # "₹12,00,000 (12 LPA)" -> "1200000"
    fields = [("First name", first), ("Last name", last), ("Email", val.get("Email", "").strip()),
              ("Country code", phone[1] or ""), ("Phone", re.sub(r"\D", "", phone[2])),
              ("Current CTC", ctc("Current CTC")), ("Expected CTC", ctc("Expected CTC"))]
    return {"links": links, "fields": [{"name": n, "value": v} for n, v in fields if v]}


BASE_TYPES = {".pdf": b"%PDF", ".docx": b"PK", ".md": b"", ".txt": b""}  # extension -> required file signature
BASE_MAX = 5 * 1024 * 1024


def base_resume(folder=HERE):
    """The user's uploaded base resume (agents/base-resume.<ext>), else None. Tailor reads it for experience facts."""
    return next((f for f in (folder / f"base-resume{e}" for e in BASE_TYPES) if f.is_file()), None)


def base_info(folder=HERE):
    f = base_resume(folder)
    return f and {"name": f.name, "size": f.stat().st_size,
                  "uploaded": datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d %H:%M")}


def save_base_resume(filename, data, folder=HERE):
    """Store an uploaded resume as base-resume.<ext>, replacing any earlier one. Returns (http code, body)."""
    ext = Path(filename).suffix.lower()
    if ext not in BASE_TYPES:
        return 400, {"error": f"upload a {', '.join(BASE_TYPES)} file"}
    if not data or len(data) > BASE_MAX:
        return 400, {"error": "file is empty or over 5 MB"}
    if not data.startswith(BASE_TYPES[ext]):
        return 400, {"error": f"that isn't a real {ext} file"}
    if ext in (".md", ".txt"):
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            return 400, {"error": "text resume must be UTF-8"}
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".base-")
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    for e in BASE_TYPES:  # one base resume at a time
        (folder / f"base-resume{e}").unlink(missing_ok=True)
    os.replace(tmp, folder / f"base-resume{ext}")
    return 200, base_info(folder)


SHELF_SRC, SHELF_BIN, SHELF_STATE = HERE / "shelf.swift", HERE / ".shelf-bin", HERE / ".shelf.json"


def shelf_state(body):
    """POST /api/shelf body {"title": str, "files": [{"label", "path"}]} -> state for the native shelf, only shared files kept."""
    files = [{"label": str(x.get("label", ""))[:20], "path": str(f)}
             for x in body.get("files") or [] if isinstance(x, dict) and (f := shared_file(str(x.get("path", ""))))]
    return {"title": str(body.get("title", ""))[:120], "files": files}


def shelf_show(state, proc):
    """Write the state atomically, then make sure the shelf window is running. Returns the (maybe new) process.
    macOS only: compiles shelf.swift once (and again after edits) with the Xcode command line tools."""
    import subprocess
    fd, tmp = tempfile.mkstemp(dir=HERE, prefix=".shelf-")
    with os.fdopen(fd, "w") as fh:
        json.dump(state, fh)
    os.replace(tmp, SHELF_STATE)
    if proc and proc.poll() is None:
        return proc
    if not SHELF_BIN.exists() or SHELF_BIN.stat().st_mtime < SHELF_SRC.stat().st_mtime:
        subprocess.run(["xcrun", "swiftc", "-O", str(SHELF_SRC), "-o", str(SHELF_BIN)], check=True)
    return subprocess.Popen([str(SHELF_BIN), str(SHELF_STATE)])


def api_set_status(con, job_id, status, **extra):
    """Returns (http code, body). extra may hold reason (str or None). Leaving 'applied' clears applied_at so undo is clean."""
    j = find(con, job_id)
    if not j:
        return 404, {"error": "no such job"}
    if status not in STATUSES:
        return 400, {"error": f"status must be one of {', '.join(STATUSES)}"}
    if set(extra) - {"reason"} or not isinstance(extra.get("reason", ""), (str, type(None))):
        return 400, {"error": "only an optional string 'reason' may go with status"}
    set_fields(con, job_id, status=status, **extra, **({} if status == "applied" else {"applied_at": None}))
    return 200, api_job(con.execute(f"SELECT {API_FIELDS}, jd FROM jobs WHERE id=?", (job_id,)).fetchone())


def serve(port):
    """Local page to mark jobs applied. Binds 127.0.0.1 only; single-threaded, so one sqlite connection is safe."""
    import mimetypes
    import subprocess
    import urllib.parse
    from http.server import BaseHTTPRequestHandler, HTTPServer

    AGENT_PROMPTS = {
        "scout": f'Read {HERE / "CREW.md"} and follow its run protocol, then read {HERE / "scout.md"} and do that job.',
        "tailor": f'Read {HERE / "CREW.md"} and follow its run protocol, then read {HERE / "tailor.md"} and do that job.',
    }

    def run_agent(handler):
        # ponytail: JSON-only guard same as other POST routes
        if "application/json" not in handler.headers.get("Content-Type", ""):
            return 415, {"error": "send application/json"}
        try:
            body = json.loads(handler.rfile.read(int(handler.headers.get("Content-Length") or 0)) or b"{}")
        except ValueError:
            return 400, {"error": "bad json"}
        agent = body.get("agent", "")
        if agent not in AGENT_PROMPTS:
            return 400, {"error": f"unknown agent, pick from: {', '.join(AGENT_PROMPTS)}"}
        lock = HERE / f".lock-{agent}"
        if lock.exists() and (time.time() - lock.stat().st_mtime) < 2700:
            return 409, {"error": f"{agent} is already running"}
        lock.write_text(str(int(time.time())))  # ponytail: pre-create so UI poll sees it before agent boots
        prompt = AGENT_PROMPTS[agent]
        ids = body.get("ids", [])
        if ids and agent == "tailor":
            prompt += f" ONLY process these job IDs (skip the rest): {', '.join(str(i) for i in ids)}"
        log = open(HERE / f".log-{agent}", "w")
        allowed = [
            "Read", "Edit", "Write",
            "Bash(python3:*)", "Bash(uv:*)", "Bash(cp:*)",
            "Bash(rm:*)", "Bash(ls:*)", "Bash(cat:*)",
            "Bash(mkdir:*)", "Bash(date:*)", "Bash(DYLD_FALLBACK_LIBRARY_PATH=*:*)",
        ]
        subprocess.Popen(
            ["/opt/homebrew/bin/claude", "-p", prompt, "--verbose",
             "--allowedTools"] + allowed,
            cwd=str(ROOT), stdout=log, stderr=log,
            start_new_session=True,
        )
        return 200, {"ok": True, "agent": agent, "ids": ids or "all"}

    con = db()
    shelf = None  # the native drag shelf process, started on the first /api/shelf

    class Handler(BaseHTTPRequestHandler):
        def reply(self, code, body, ctype="application/json"):
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
            if path == "/":
                return self.reply(200, (HERE / "applied.html").read_bytes(), "text/html; charset=utf-8")
            if path == "/sw.js":
                return self.reply(200, (HERE / "sw.js").read_bytes(), "application/javascript")
            if path == "/api/jobs":
                return self.reply(200, api_jobs(con))
            if path == "/api/settings":
                return self.reply(200, {"settings": load_settings(), "levels": LEVELS})
            if path == "/api/agent-status":
                status = {}
                for a in AGENT_PROMPTS:
                    lock = HERE / f".lock-{a}"
                    if lock.exists() and (time.time() - lock.stat().st_mtime) < 2700:
                        status[a] = {"running": True, "since": lock.stat().st_mtime}
                    else:
                        status[a] = {"running": False}
                return self.reply(200, status)
            if path == "/api/me":
                return self.reply(200, {**profile_me(), "base": base_info()})
            f = shared_file(path)
            if f:
                ctype = "text/plain; charset=utf-8" if f.suffix == ".md" else mimetypes.guess_type(f.name)[0] or "application/octet-stream"
                return self.reply(200, f.read_bytes(), ctype)
            self.reply(404, {"error": "not found"})

        def do_POST(self):
            nonlocal shelf
            if self.path == "/api/base-resume":
                # raw file body + X-Filename header. The custom header forces a CORS preflight (never answered),
                # so other sites can't post here; that's the same guard the JSON-only rule gives the other routes.
                name = self.headers.get("X-Filename")
                size = int(self.headers.get("Content-Length") or 0)
                if not name:
                    return self.reply(400, {"error": "send the X-Filename header"})
                if size > BASE_MAX:
                    return self.reply(413, {"error": "file is over 5 MB"})
                return self.reply(*save_base_resume(urllib.parse.unquote(name), self.rfile.read(size)))
            if self.path == "/api/run-agent":
                return self.reply(*run_agent(self))
            if self.path == "/api/shutdown":
                self.reply(200, {"ok": True})
                import threading
                threading.Thread(target=lambda: (time.sleep(0.3), os._exit(0)), daemon=True).start()
                return
            m = re.fullmatch(r"/api/jobs/(\d+)", self.path)
            if not m and self.path not in ("/api/shelf", "/api/settings"):
                return self.reply(404, {"error": "not found"})
            # JSON-only: a cross-site form can't send it without a CORS preflight, which we never answer
            if "application/json" not in self.headers.get("Content-Type", ""):
                return self.reply(415, {"error": "send application/json"})
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            except ValueError:
                return self.reply(400, {"error": "bad json"})
            if not isinstance(body, dict):
                return self.reply(400, {"error": "send a JSON object"})
            if self.path == "/api/settings":  # scout's search limits, from the page's settings dialog
                return self.reply(*save_settings(body))
            if self.path == "/api/shelf":  # show this job's files in the native shelf window, to drag into uploads
                try:
                    shelf = shelf_show(shelf_state(body), shelf)
                except (OSError, subprocess.CalledProcessError) as e:
                    return self.reply(500, {"error": f"shelf unavailable: {e}"})
                return self.reply(200, {"ok": True})
            self.reply(*api_set_status(con, int(m.group(1)), body.pop("status", None), **body))

        def log_message(self, fmt, *args):
            if self.command == "POST":
                sys.stderr.write(f"{now()} {fmt % args}\n")

    print(f"Mark-applied page: http://127.0.0.1:{port}/  (Ctrl+C to stop)")
    HTTPServer(("127.0.0.1", port), Handler).serve_forever()


# ------------------------------------------------------------------ CLI
def show_line(j):
    score = f"[{j['score']}]" if j["score"] is not None else "[-]"
    return f"#{j['id']} {score} {j['status']} | {j['slug'] or '-'} | {j['company']} | {j['role']} | {j['location'] or ''} | {j['source'] or ''} | {j['url'] or ''}"


def selftest():
    assert wanted("Senior Frontend Engineer", "Bengaluru, India")
    assert wanted("Software Engineer, Front-End", "Remote - India")
    assert wanted("Full Stack Engineer (React)", "Gurugram")
    assert wanted("Senior Frontend Engineer", "Remote")
    assert wanted("Frontend Engineer", "Singapore / Bengaluru")
    assert not wanted("Senior Frontend Engineer", "Remote - US")
    mid_up = {**SETTINGS_DEFAULT, "levels": ["mid", "senior", "lead"]}
    assert not wanted("Frontend Intern", "Bengaluru", "", mid_up)
    assert not wanted("Staff Frontend Engineer", "Bengaluru", "", mid_up)
    assert not wanted("Software Engineer I, Frontend", "Bengaluru", "", mid_up)
    # nothing set = wide: every level and any years pass
    assert wanted("Staff Frontend Engineer", "Bengaluru") and wanted("Frontend Intern", "Bengaluru")
    assert wanted("Senior Frontend Engineer", "Bengaluru", "Needs 12+ years of experience")
    assert not wanted("Full Stack Engineer (Backend heavy)", "Bengaluru")
    assert wanted("Senior Software Engineer II, Frontend", "Bengaluru")
    assert not wanted("Backend Engineer", "Bengaluru")
    assert not wanted("Senior Frontend Engineer", "San Francisco, CA")
    assert not wanted("Senior Fullstack Engineer", "Europe remote")
    assert not wanted("Software Engineer, Full Stack", "San Francisco HQ remote")
    with tempfile.TemporaryDirectory() as d:
        con = db(Path(d) / "t.db")
        rid = run_start(con, "scout")
        assert add(con, url="https://x/1", company="A", role="FE", status="candidate", run_id=rid)
        assert not add(con, url="https://x/1", company="A", role="FE", status="scouted")  # known url: ignored, not overwritten
        assert find(con, "https://x/1")["status"] == "candidate"
        set_fields(con, "https://x/1", status="ready", slug="A", score=8)
        set_fields(con, "A", status="applied")
        assert find(con, "A")["applied_at"] == now()[:10]
        for bad in ({"status": "bogus"}, {"nope": 1}):
            try:
                set_fields(con, "A", **bad)
                raise AssertionError(bad)
            except SystemExit:
                pass
        run_end(con, rid, "ok")
        assert con.execute("SELECT notes FROM runs").fetchone()[0] == "ok"
        add(con, company="NoKey", role="FE", status="ready")  # no slug, no url: reachable by id only
        nk = con.execute("SELECT id FROM jobs WHERE company='NoKey'").fetchone()[0]
        code, j = api_set_status(con, nk, "applied")
        assert code == 200 and j["status"] == "applied" and j["applied_at"] == now()[:10]
        code, j = api_set_status(con, nk, "ready")  # undo clears the date
        assert code == 200 and j["status"] == "ready" and j["applied_at"] is None
        assert api_set_status(con, nk, "bogus")[0] == 400
        assert api_set_status(con, 99999, "applied")[0] == 404
        code, j = api_set_status(con, nk, "skipped", reason=STALE)  # mark stale
        assert code == 200 and j["status"] == "skipped" and j["reason"] == STALE
        code, j = api_set_status(con, nk, "ready", reason=None)  # undo restores old reason
        assert code == 200 and j["status"] == "ready" and j["reason"] is None
        assert api_set_status(con, nk, "ready", slug="x")[0] == 400  # only reason rides along
        assert api_set_status(con, nk, "ready", reason=5)[0] == 400
        assert yoe("3-5 years of React; 5+ years overall") == 5
        assert yoe("4–6 yrs frontend") == 4 and yoe("5 to 8 years") == 5 and yoe("3 years of experience") == 3
        assert yoe("founded 10 years ago", None) is None and yoe(None) is None
        assert api_set_status(con, nk, "ready")[1]["yoe"] is None  # page always gets the key
        assert not feedback(con)
        (Path(d) / "p.md").write_text("x\n- Name: Ada B Lovelace\n- Email: e@x\n- Phone: +44 7700 900 123\n"
                                      "- LinkedIn: https://l/x/\n- GitHub: https://g/y\n"
                                      "- Current CTC: ₹12,00,000 (12 LPA)\n- Expected CTC: ₹18,00,000 (18 LPA)\n")
        assert shared_file("resumes/../agents/jobs.db") is None and shared_file("/etc/passwd") is None
        st = shelf_state({"title": "X", "files": [{"label": "Bad", "path": "agents/jobs.db"}, "junk", {"path": "/etc/passwd"}]})
        assert st == {"title": "X", "files": []}, st
        bd = Path(d)
        sp = bd / "s.json"
        assert load_settings(sp) == SETTINGS_DEFAULT
        assert save_settings({"min_years": 5, "max_years": 3}, sp)[0] == 400
        assert save_settings({"levels": ["boss"]}, sp)[0] == 400 and save_settings({"levels": "senior"}, sp)[0] == 400
        assert save_settings({"min_years": None, "max_years": 3, "levels": [], "min_score": None}, sp)[0] == 200  # blanks ok
        assert save_settings({"min_years": 4, "max_years": None}, sp)[0] == 200
        assert "Levels allowed: not set (any level)" in settings_text(SETTINGS_DEFAULT)
        assert "Experience: not set" in settings_text(SETTINGS_DEFAULT) and "Experience: 4–any yrs" in settings_text(load_settings(sp))
        sp.unlink()
        assert save_settings({"min_score": "7"}, sp)[0] == 400 and save_settings({"hack": 1}, sp)[0] == 400
        assert save_settings([], sp)[0] == 400
        code, s = save_settings({"max_years": 6, "levels": ["staff", "senior"], "remote": False}, sp)
        assert code == 200 and s["levels"] == ["senior", "staff"] and load_settings(sp)["max_years"] == 6
        assert wanted("Staff Frontend Engineer", "Bengaluru", "", s)  # staff now allowed
        assert not wanted("Lead Frontend Engineer", "Bengaluru", "", s)  # lead no longer allowed
        assert not wanted("Senior Frontend Engineer", "Bengaluru", "Needs 8+ years of experience", s)  # over max_years
        assert wanted("Senior Frontend Engineer", "Bengaluru", "Needs 5+ years of experience", s)
        assert not wanted("Senior Frontend Engineer", "Remote", "", s)  # remote switched off
        assert "Experience: 0–6 yrs" in settings_text(s) and "skip any other: junior, mid, lead" in settings_text(s)
        code, s = save_settings({"following": ["linkedin.com/in/ada-l?x=1", "https://in.linkedin.com/in/ada-l/details/", " https://www.linkedin.com/in/bob "]}, sp)
        assert code == 200 and s["following"] == ["https://www.linkedin.com/in/ada-l/", "https://www.linkedin.com/in/bob/"], s
        assert "/in/bob/recent-activity/all/" in settings_text(s) and "Following: nobody" in settings_text(SETTINGS_DEFAULT)
        for bad in ("x", [5], ["https://www.linkedin.com/company/x/"], ["https://evil.com/linkedin.com/in/x"]):
            assert save_settings({"following": bad}, sp)[0] == 400, bad
        assert base_resume(bd) is None
        assert save_base_resume("cv.exe", b"MZ", bd)[0] == 400
        assert save_base_resume("cv.pdf", b"<html>", bd)[0] == 400  # wrong signature
        assert save_base_resume("cv.md", b"\xff\xfe", bd)[0] == 400  # not UTF-8
        assert save_base_resume("../../cv.PDF", b"%PDF-1.7 x", bd)[0] == 200 and base_resume(bd).name == "base-resume.pdf"
        assert save_base_resume("cv.md", b"# Me", bd)[1]["name"] == "base-resume.md" and base_resume(bd).read_text() == "# Me"
        assert not (bd / "base-resume.pdf").exists()  # replaced, not kept alongside
        me = profile_me(Path(d) / "p.md")
        assert me["links"] == [{"name": "LinkedIn", "url": "https://l/x/"}, {"name": "GitHub", "url": "https://g/y"}]
        assert {f["name"]: f["value"] for f in me["fields"]} == {
            "First name": "Ada B", "Last name": "Lovelace", "Email": "e@x", "Country code": "+44",
            "Phone": "7700900123", "Current CTC": "1200000", "Expected CTC": "1800000"}
        api_set_status(con, nk, "skipped", reason=UNSUITABLE + ": backend-heavy")
        assert [r["id"] for r in feedback(con)] == [nk]
        try:
            from openpyxl import Workbook
        except ImportError:
            print("(openpyxl missing: skipped Mark applied test)")
        else:
            add(con, url="https://x/2", company="B", role="FE", status="ready")
            add(con, url="https://x/3", company="C", role="FE", status="ready")
            b, c = (find(con, u)["id"] for u in ("https://x/2", "https://x/3"))
            wb = Workbook()
            wb.active.append([MARK, "Company", "id"])
            wb.active.append(["Yes", "B", b])
            wb.active.append([None, "C", c])
            wb.save(Path(d) / "t.xlsx")
            harvest_marks(con, Path(d) / "t.xlsx")
            assert find(con, "https://x/2")["status"] == "applied"
            assert find(con, "https://x/3")["status"] == "ready"
    print("selftest ok")


def main(argv):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("action", choices=["start", "end"])
    r.add_argument("arg", help="agent name (start) or run id (end)")
    r.add_argument("notes", nargs="?", default="")
    sub.add_parser("ats").add_argument("--run", type=int, required=True)
    a = sub.add_parser("add")
    a.add_argument("--run", type=int, dest="run_id")
    for c in ("status", "company", "role"):
        a.add_argument("--" + c, required=True)
    for c in ("url", "slug", "location", "posted", "source", "why", "flags", "reason"):
        a.add_argument("--" + c)
    a.add_argument("--score", type=int)
    s = sub.add_parser("set")
    s.add_argument("key")
    s.add_argument("pairs", nargs="+", help="field=value")
    l = sub.add_parser("list")
    l.add_argument("status", nargs="?", choices=STATUSES)
    l.add_argument("--run", type=int)
    l.add_argument("--limit", type=int, default=100)
    l.add_argument("--jd", action="store_true", help="also print each job's saved description (first 3000 chars)")
    sub.add_parser("show").add_argument("key")
    sub.add_parser("known").add_argument("keys", nargs="+")
    c = sub.add_parser("company")
    c.add_argument("action", choices=["add"])
    for x in ("name", "ats", "token"):
        c.add_argument(x)
    sub.add_parser("report")
    sub.add_parser("serve").add_argument("--port", type=int, default=8765)
    sub.add_parser("feedback").add_argument("--limit", type=int, default=60)
    sub.add_parser("settings")
    sub.add_parser("selftest")
    o = p.parse_args(argv)

    if o.cmd == "selftest":
        return selftest()
    if o.cmd == "settings":
        return print(settings_text(load_settings()))
    con = db()
    if o.cmd == "run":
        if o.action == "start":
            print(run_start(con, o.arg))
        else:
            run_end(con, int(o.arg), o.notes)
    elif o.cmd == "ats":
        pull_ats(con, o.run)
    elif o.cmd == "add":
        f = {k: v for k, v in vars(o).items() if k in FIELDS}
        print("added" if add(con, **f) else f"dup (already known): {o.url}")
    elif o.cmd == "set":
        pairs = dict(x.split("=", 1) for x in o.pairs)
        if "score" in pairs:
            pairs["score"] = int(pairs["score"])
        set_fields(con, o.key, **pairs)
        print("ok")
    elif o.cmd == "list":
        where, args = [], []
        if o.status:
            where.append("status=?"); args.append(o.status)
        if o.run:
            where.append("run_id=?"); args.append(o.run)
        sql = f"SELECT * FROM jobs {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY score IS NULL, score DESC, found_at LIMIT ?"
        for j in con.execute(sql, (*args, o.limit)):
            print(show_line(j))
            if o.jd and j["jd"]:
                print("    " + j["jd"][:3000] + "\n")
    elif o.cmd == "show":
        j = find(con, o.key)
        if not j:
            raise SystemExit(f"not found: {o.key}")
        for k in j.keys():
            print(f"{k}: {j[k]}")
    elif o.cmd == "known":
        for k in o.keys:
            if k.startswith("http"):
                j = find(con, k)
                print(f"{k} -> {show_line(j) if j else 'new'}")
            else:
                hits = con.execute("SELECT * FROM jobs WHERE company LIKE ? ORDER BY found_at DESC", (f"%{k}%",)).fetchall()
                print(f"{k} -> {len(hits)} known")
                for j in hits:
                    print("   " + show_line(j))
    elif o.cmd == "company":
        with con:
            con.execute("INSERT OR REPLACE INTO companies VALUES(?,?,?)", (o.name, o.ats, o.token))
        print("ok")
    elif o.cmd == "feedback":
        rows = feedback(con, o.limit)
        print(f"{len(rows)} jobs the user marked unsuitable (newest first). Reason after '|'; scout's why after '//'.")
        for j in rows:
            print(f"{show_line(j)}\n    | {j['reason']}\n    // {j['why'] or '-'}")
    elif o.cmd == "report":
        report(con)
    elif o.cmd == "serve":
        con.close()
        serve(o.port)


if __name__ == "__main__":
    main(sys.argv[1:])
