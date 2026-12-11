#!/usr/bin/env python3
"""Build tailored one-page resumes (layout = Frontend-Chitransh-Resume.pdf).

Run:  DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib uv run --with weasyprint --with pypdf python build.py [slug ...]
Job content lives in jobs.py; this file is layout + validation only.
"""
import html
import re
import sys
from datetime import date
from pathlib import Path

from weasyprint import HTML
from weasyprint.formatting_structure.boxes import LineBox

from jobs import JOBS

OUT = Path(__file__).parent / "resumes"
BLUE = "#1155cc"

# phone + email come from agents/profile.md (private, not in the repo): "- Phone: ..." / "- Email: ..." lines
_PROFILE = Path(__file__).parent / "agents" / "profile.md"
_ME = dict(re.findall(r"^- ([^:\n]+): (.+)$", _PROFILE.read_text(), re.M)) if _PROFILE.is_file() else {}
CONTACT = " | ".join(html.escape(_ME[k].strip()) for k in ("Phone", "Email") if k in _ME)

DEFAULT_PROJECTS = [
    ("Bob", "https://chitransh.dev/apps/bob/", "Self-Hosted AI App Builder for Mac", [
        "Built a Mac app hosting small phone apps: users describe one and **Claude** builds, tests & ships it via a sealed **MCP** tool harness.",
        "Shipped row-level **RBAC**, Google/email-code/passkey sign-in, real-time sync, push, installable offline **PWAs**, feature flags & analytics.",
    ]),
    ("Stylophone", "https://chitransh.dev/apps/stylophone/", "Drum & Bass Sequencer and Groove Coach", [
        "Built a **React** + **Vite** + **Tone.js** 64-step sequencer with 12 drum voices, 4 kits, bass transpose, a visualizer pad & guided lessons.",
        "Designed a compose → guided-practice flow that walks players through each pattern row on the hardware with live pad highlighting.",
    ]),
]


# Current job. Default bullets for every resume; a job dict may override with its own "sleepiz" list.
SLEEPIZ = [
    "Set up medical-grade **QMS** documentation automation: **SRS/SWRS** requirements, a reusable test bank & test reports.",
    "Built a **Next.js** + **TypeScript** **patient-monitoring dashboard** for care-home staff, covering **10K+ patients** across providers.",
    "Migrated all apps to a **Turborepo** monorepo; shipped **inventory management** & an in-house **support-ticket** viewer.",
    "Set up **Claude Code** agentic workflows across development, QA & deployments.",
]


def rich(s):
    parts = html.escape(s, quote=False).split("**")
    return "".join(f"<b>{p}</b>" if i % 2 else p for i, p in enumerate(parts))


def li(items):
    return "\n".join(f"<li>{rich(x)}</li>" for x in items)


CSS = f"""
@page {{ size: letter; margin: 28pt 34.8pt 22pt 34.8pt; }}
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
body {{ font-family: "Liberation Sans", Arial, Helvetica, sans-serif; color: #000; font-size: 9pt; line-height: 1.14; }}
h1 {{ font-size: 20pt; font-weight: bold; letter-spacing: .3pt; }}
.contact {{ font-size: 9.3pt; margin-top: 2pt; }}
.title {{ font-size: 9.3pt; margin-top: 1pt; margin-bottom: 2pt; }}
a {{ color: {BLUE}; text-decoration: underline; }}
h2 {{ font-size: 11.4pt; font-weight: bold; text-transform: uppercase; border-bottom: 0.9pt solid #000;
      margin-top: 5pt; margin-bottom: 2pt; padding-bottom: 1pt; }}
.summary {{ font-size: 9pt; margin-top: 1pt; line-height: 1.3; }}
p.sk {{ font-size: 8.9pt; margin: 0.55pt 0; }}
h3 {{ font-size: 10.1pt; font-weight: bold; margin-top: 3.8pt; }}
h3 .date {{ font-weight: normal; }}
.date {{ font-size: 8.7pt; font-style: italic; margin-bottom: 1pt; }}
ul {{ list-style: none; margin: 1pt 0 0 0; }}
li {{ font-size: 8.85pt; line-height: var(--lh, 1.26); padding-left: 12pt; text-indent: -12pt; margin: var(--lm, 1.5pt) 0; }}
li::before {{ content: "\\2022"; padding-right: 6pt; }}
.edu li {{ font-size: 9pt; }}
"""


def render_html(job, lh=1.26, lm=1.5):
    skills = "\n".join(f'<p class="sk"><b>{html.escape(k)}:</b> {html.escape(v)}</p>' for k, v in job["skills"])
    projects = "\n".join(
        f'<h3><a href="{url}">{name}</a> | {html.escape(label)}</h3>\n<ul>{li(items)}</ul>'
        for name, url, label, items in job.get("projects", DEFAULT_PROJECTS)
    )
    exp = [
        ("Sleepiz", "Senior Frontend Engineer", "Aug 2026 &ndash; Present", job.get("sleepiz", SLEEPIZ)),
        ("Nivoda LLP", "Software Development Engineer II", "May 2024 &ndash; Apr 2026 | Remote", job["nivoda"]),
        ("Delhivery Pvt. Ltd.", "Software Development Engineer I", "Aug 2022 &ndash; Apr 2024 | Gurugram, India", job["delhivery"]),
        ("Classplus", "Software Development Engineer I", "Dec 2020 &ndash; Aug 2022 | Noida, India", job["classplus"]),
    ]
    exp_html = "\n".join(
        (f'<h3>{c} | {t}</h3>\n<p class="date">{d}</p>\n<ul>{li(b)}</ul>' if b
         else f'<h3>{c} | {t} <span class="date">&nbsp;| {d}</span></h3>')  # no bullets yet: one line
        for c, t, d, b in exp
    )
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Chitransh Joshi - Resume - {html.escape(job['company'])}</title><style>{CSS}
:root {{ --lh: {lh}; --lm: {lm}pt; }}</style></head><body>
<h1>CHITRANSH JOSHI</h1>
<p class="contact">{CONTACT} |
 <a href="https://chitransh.dev/">Portfolio</a> |
 <a href="https://github.com/chitranshjoshi99">GitHub</a> |
 <a href="https://www.linkedin.com/in/chitransh-joshi-748142159/">LinkedIn</a></p>
<p class="title">{html.escape(job['title'])} | Gurugram, India</p>
<h2>Professional Summary</h2>
<p class="summary">{html.escape(job['summary'])}</p>
<h2>Technical Skills</h2>
{skills}
<h2>Work Experience</h2>
{exp_html}
<h2>Projects</h2>
{projects}
<h2>Education</h2>
<ul class="edu"><li>B.Tech in Computer Science &amp; Engineering | APJ Abdul Kalam Technical University, UP (2016 &ndash; 2020)</li></ul>
</body></html>"""


def walk(box):
    yield box
    for child in getattr(box, "children", []):
        yield from walk(child)


def inspect(doc):
    """Return (pages, fill_ratio, wrapped_lines) for a rendered document."""
    page = doc.pages[0]
    boxes = [b for p in doc.pages for b in walk(p._page_box)]
    bottom = max(b.position_y + b.height for b in boxes if isinstance(b, LineBox))
    content_h = page.height - 28 * 4 / 3 - 22 * 4 / 3  # pt -> px (96dpi)
    top = 28 * 4 / 3
    wrapped = []
    for b in boxes:
        tag = getattr(b, "element_tag", None)
        if tag in ("li", "p") and b.__class__.__name__ == "BlockBox":
            lines = [c for c in walk(b) if isinstance(c, LineBox)]
            if "summary" in (b.element.get("class") or ""):
                if len(lines) > 4:
                    wrapped.append(f"[summary is {len(lines)} lines, max 4]")
            elif len(lines) > 1:
                wrapped.append("".join(t.text for l in lines for t in walk(l) if hasattr(t, "text"))[:70])
    return len(doc.pages), (bottom - top) / content_h, wrapped


def fit(job):
    # ponytail: fixed spacing ladder; loosen line spacing until the page is ~full but still one page
    best = None
    for lh, lm in [(1.2, 1.0), (1.26, 1.5), (1.3, 1.8), (1.34, 2.1), (1.38, 2.4), (1.42, 2.7)]:
        doc = HTML(string=render_html(job, lh, lm)).render()
        pages, fill, wrapped = inspect(doc)
        if pages > 1:
            break
        best = (doc, fill, wrapped, lh)
        if fill > 0.975:
            break
    return best, doc, wrapped


# ponytail: on overflow, trim project bullets first (down to 1 per project), then the last (least relevant)
# bullet of the oldest role; floors keep every role credible
TRIM_ORDER = [("classplus", 2), ("delhivery", 4), ("nivoda", 6)]


def trim_one(job):
    """Drop one bullet in place; return what was trimmed, or None if nothing is left to trim."""
    projects = job.get("projects", DEFAULT_PROJECTS)
    for i in reversed(range(len(projects))):
        name, url, label, items = projects[i]
        if len(items) > 1:
            job["projects"] = projects[:i] + [(name, url, label, items[:-1])] + projects[i + 1:]
            return f"project {name}"
    for key, floor in TRIM_ORDER:
        if len(job[key]) > floor:
            job[key] = job[key][:-1]
            return key
    return None


def build(job):
    job, dropped = dict(job), []
    while True:
        best, doc, wrapped = fit(job)
        if best:
            break
        what = trim_one(job)
        if what is None:
            print(f"{job['slug']}: OVERFLOW ({len(doc.pages)} pages)")
            for w in wrapped:
                print(f"   WRAPS: {w}")
            return
        dropped.append(what)
    doc, fill, wrapped, lh = best
    OUT.mkdir(exist_ok=True)
    path = OUT / f"{job['slug']}-Chitransh-Resume.pdf"
    doc.write_pdf(path)
    print(f"{path.name}: 1 page, fill {fill:.0%}, lh {lh}" + (f", trimmed last bullet of: {', '.join(dropped)}" if dropped else ""))
    for w in wrapped:
        print(f"   WRAPS: {w}")


COVER_CSS = CSS + """
@page { margin: 50pt 60pt 50pt 60pt; }
p.body { font-size: 10.5pt; line-height: 1.45; margin-top: 9pt; }
p.meta { font-size: 10.5pt; line-height: 1.45; margin-top: 18pt; }
hr { border: none; border-top: 0.9pt solid #000; margin-top: 6pt; }
"""


def build_cover(job):
    """One-page cover letter sharing the resume header; job['cover'] is a list of paragraphs."""
    body = "\n".join(f'<p class="body">{html.escape(p)}</p>' for p in job["cover"])
    doc = HTML(string=f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Chitransh Joshi - Cover Letter - {html.escape(job['company'])}</title><style>{COVER_CSS}</style></head><body>
<h1>CHITRANSH JOSHI</h1>
<p class="contact">{CONTACT} |
 <a href="https://chitransh.dev/">Portfolio</a> |
 <a href="https://github.com/chitranshjoshi99">GitHub</a> |
 <a href="https://www.linkedin.com/in/chitransh-joshi-748142159/">LinkedIn</a></p>
<hr>
<p class="meta">{date.today():%-d %B %Y}<br>Hiring Team, {html.escape(job['company'])}<br>Re: {html.escape(job['role'])}</p>
<p class="body">Dear Hiring Team,</p>
{body}
<p class="body">Sincerely,<br>Chitransh Joshi</p>
</body></html>""").render()
    out = Path(__file__).parent / "cover-letters"
    out.mkdir(exist_ok=True)
    path = out / f"{job['slug']}-Chitransh-CoverLetter.pdf"
    doc.write_pdf(path)
    print(f"{path.name}: {len(doc.pages)} page(s)" + ("  <-- OVERFLOW" if len(doc.pages) > 1 else ""))


def write_table():
    rows = sorted(JOBS, key=lambda j: j["posted"], reverse=True)
    lines = [
        "# Frontend Job Matches",
        "",
        "Newest first. Run 1 = high pay + strong tech culture; later runs loosen filters.",
        "",
        "| Posted | Run | Company | Role | Location | Why it made the cut | Job Link | Resume |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for j in rows:
        pdf = f"resumes/{j['slug']}-Chitransh-Resume.pdf"
        lines.append(
            f"| {j['posted']} | {j['run']} | {j['company']} | {j['role']} | {j['location']} | {j['why']} "
            f"| [Apply]({j['url']}) | [{Path(pdf).name}]({pdf}) |"
        )
    (Path(__file__).parent / "Jobs.md").write_text("\n".join(lines) + "\n")
    print("Jobs.md written")
    # Jobs.xlsx now comes from the crew tracker (agents/jobs.db); new hand-made jobs.py entries join it as "ready"
    sys.path.insert(0, str(Path(__file__).parent / "agents"))
    import crew
    crew.report()


if __name__ == "__main__":
    want = set(sys.argv[1:])
    for job in JOBS:
        if not want or job["slug"] in want:
            build(job)
            if "cover" in job:
                build_cover(job)
    write_table()
