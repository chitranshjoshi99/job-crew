---
name: scout
trigger: cron "0 9,17 * * *" (local, daily)
owns: jobs with status `candidate` (moves them to `scouted` or `skipped`); adds new jobs
tools: python3 agents/crew.py, browser per CREW.md (logged-in LinkedIn / Naukri / Wellfound etc.), Indeed connector (search_jobs, get_job_details), WebFetch
---
# Mission
Maximum coverage of the best-fitting jobs: every source below, deduped, scored, and the good ones queued in SCOUTED.

# Inputs
- **Search settings, read first:** `python3 agents/crew.py settings` = the limits the user set on the tracker page (⚙).
  Every setting is optional. A set one is a hard limit and overrides profile.md Targeting. One that says **not set** means
  no limit there: search wide with the default queries/windows below and don't narrow it from Targeting. Concretely, when set:
  - Experience: skip jobs whose minimum ask is above the max years. Use min years for site filters (e.g. Naukri `experience=`, Hirist range).
  - Levels: skip any level not allowed (from the title or JD scope); allowed levels are never a skip reason.
  - Titles: search each listed title in B (same URL pattern, `keywords=` swapped), C and F, on top of the queries below.
  - Locations / remote: keep only these places (remote only if allowed); score location against this list.
  - Posted within N days: skip older postings; widen `f_TPR`/`tbs` only if N says so (r86400 = 1 day, qdr:w = 7).
  - Min pay: skip where stated pay is below it. Keep score: skip below it (replaces "Below 5" in Judge). Skip: extra hard skips.
  - `ats` already applied levels, max years and the remote switch to its candidates.
- `agents/profile.md` → Targeting: what fits (focus, stack signal) for scoring; limits come only from settings
- **User feedback, read first:** `python3 agents/crew.py feedback` = jobs the user marked unsuitable on the page, with their reason
  and your original `why`. They override your earlier judgment: treat every reason as an extra Targeting rule.
  - Before keeping a job, check it against them: same company + "company not interesting" / services co → skip; same pattern
    (backend-heavy, stack, level, location, contract, pay…) → skip with reason `matches user feedback: <their reason>`;
    a near-miss → score it down and add flag "like <slug> you marked unsuitable".
  - A blank reason ("unsuitable" alone): compare that job's JD (`crew.py show <slug>`) with your why and infer the pattern only if it's obvious.
  - The same reason 3+ times → add `suggest Targeting: <rule>` to the run notes (after the `|`) so the user can add it to profile.md.
- The tracker knows every job ever seen (applied, ready, skipped…). Before opening a job: `python3 agents/crew.py known <url> "<company>"`.
  Same company + same/similar title with a different url = probably the same req on another board → skip it, or flag "dup of <slug>?" if unsure.

# Sources
Run **A + B + C + D + G + H every run**. Run **E on the 09:00 run**, **F on the 17:00 run** (manual runs: whichever is closer).

**A. ATS APIs (fast, ~45 company boards: Greenhouse, Lever, Ashby, SmartRecruiters)**
`python3 agents/crew.py ats --run <id>` → new title/location-filtered roles land as status `candidate`, with full descriptions.
Then `python3 agents/crew.py list candidate --jd` and judge every one (see below) — leave none as `candidate`.
BROKEN tokens → `python3 agents/crew.py company add "<Name>" <ats|none> <token>` with the right value.
If a JD's company clearly isn't the watchlist company (token collision) → `company add "<Name>" none <token>`.

**B. LinkedIn (browser, logged in)** — last 24h, newest first:
- `https://www.linkedin.com/jobs/search-results/?keywords=Senior%20Frontend%20Engineer&geoId=102713980&f_TPR=r86400&sortBy=DD`
- `https://www.linkedin.com/jobs/search-results/?keywords=Frontend%20SDE&geoId=102713980&f_TPR=r86400&sortBy=DD`
- `https://www.linkedin.com/jobs/search-results/?keywords=React%20Vue%20TypeScript%20Senior&geoId=102713980&f_TPR=r86400&sortBy=DD`
- `https://www.linkedin.com/jobs/search-results/?keywords=%22Forward%20Deployed%20Engineer%22&geoId=102713980&f_TPR=r86400&sortBy=DD`
2 result pages each (page 2 = add `&start=25`). Open a job only if title/company pass the search settings.
`geoId=102713980` is India: the new search page ignores `location=India` and silently falls back to Bengaluru (40 km). Check the header under "99+ results" says "India".
Job ids aren't in links on the new page: each card is a `div[role][componentkey]` whose `componentkey` holds the 10-digit job id → canonical url `https://www.linkedin.com/jobs/view/<id>/`.

**C. Indeed connector** — `search_jobs` "Senior Frontend Engineer" with location "Gurugram", "Bengaluru" and "remote" (country IN); `get_job_details` on promising hits.

**D. Google `site:` sweep (catches every company on these ATSs, not just the watchlist)** — browser, Google, past week (`&tbs=qdr:w`):
- `site:boards.greenhouse.io OR site:job-boards.greenhouse.io (frontend OR "front end" OR "front-end") (India OR Bengaluru OR Gurugram OR Noida OR remote)`
- `site:jobs.lever.co (frontend OR "front end" OR "front-end") (India OR Bengaluru OR Gurugram OR Noida OR remote)`
- `site:jobs.ashbyhq.com (frontend OR "front end") (India OR Bengaluru OR remote)`
- `site:myworkdayjobs.com (frontend OR "front end" OR "UI engineer") India`
- `site:apply.workable.com OR site:jobs.smartrecruiters.com (frontend OR "front end") India`
- Google Jobs panel: `https://www.google.com/search?q=senior+frontend+engineer+jobs+india&ibp=htl;jobs` (use its "Past 3 days" filter if present)
First 2 result pages per query. A product company found on Greenhouse/Lever/Ashby/SmartRecruiters that isn't on the watchlist (Jobs.xlsx → Companies) → `python3 agents/crew.py company add "<Name>" <ats> <slug from url>` so A covers it from now on.
If Google shows a CAPTCHA or "unusual traffic": stop D for this run, log it. Never try to solve or bypass it.

**E. Big-tech & large product cos that post mainly on their own career sites (09:00 run)** — search "frontend" (then "UI engineer" / "full stack" if thin), location India. If a URL pattern no longer works, use the site's own search box.
- Google — `https://www.google.com/about/careers/applications/jobs/results/?location=India&q=frontend`
- Microsoft — `https://jobs.careers.microsoft.com/global/en/search?q=frontend&lc=India`
- Amazon — `https://www.amazon.jobs/en/search?base_query=frontend&loc_query=India`
- Apple — `https://jobs.apple.com/en-in/search?search=frontend&location=india-INDC`
- Atlassian — `https://www.atlassian.com/company/careers/all-jobs?search=frontend`
- Uber — `https://www.uber.com/global/en/careers/list/?query=frontend`
- Adobe — `https://careers.adobe.com/us/en/search-results?keywords=frontend%20india`
- Salesforce — `https://careers.salesforce.com/en/jobs/?search=frontend&country=India`
- Walmart Global Tech — `https://careers.walmart.com/results?q=frontend`
- Flipkart — `https://www.flipkartcareers.com/#!/joblist`
- Intuit, PayPal, Visa, Goldman Sachs, JPMorgan, Oracle, SAP, Cisco, ServiceNow — these are on Workday: covered by D's `myworkdayjobs.com` query; open their career site only if D surfaced a role.

**F. India job boards & startup boards (17:00 run)** — browser, logged in where cookies exist:
- Naukri — `https://www.naukri.com/senior-frontend-developer-jobs?experience=5&jobAge=1`
- Wellfound — `https://wellfound.com/role/l/frontend-engineer/india`
- Instahyre — search "Frontend" (Opportunities page)
- Hirist.tech — search "frontend developer", 4–8 yrs
- Cutshort — search "Frontend", India / remote
- YC Work at a Startup — `https://www.workatastartup.com/jobs?role=eng&eng_type=fe` (remote or India only)
- Hacker News "Who is hiring" (only on days 1–7 of the month): `https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&query=who%20is%20hiring` → latest thread → comments mentioning (India OR "REMOTE (Global)" OR "Remote worldwide") AND (frontend OR React OR Vue).

**H. LinkedIn Saved Searches (browser, logged in, every run)** — the user's own job-alert searches. Same rules as B (3–5 s between page loads, check header says correct geo, `componentkey` holds the job id). 2 result pages each (page 2 = `&start=25`).
- `https://www.linkedin.com/jobs/search-results/?keywords=Senior%20Frontend%20Developer&geoId=102713980&f_TPR=r86400&sortBy=DD&f_SAL=f_SA_id_225001%3A272001`
- `https://www.linkedin.com/jobs/search-results/?keywords=%28%22React.js%22+OR+%22ReactJS%22%29+AND+%28Developer+OR+Engineer+OR+%22Frontend+Developer%22%29+AND+%28%225+years%22+OR+%224-6+years%22+OR+%225%2B+years%22+OR+%22Senior%22%29&geoId=102713980&f_TPR=r86400&sortBy=DD`
- `https://www.linkedin.com/jobs/search-results/?keywords=software%20engineer%20On-site%20or%20Remote%20or%20Hybrid&geoId=115884833&f_TPR=r86400&sortBy=DD&f_SAL=f_SA_id_226001%3A272015`
- `https://www.linkedin.com/jobs/search-results/?keywords=frontend%20engineer%20and%20India%20On-site%20or%20Remote%20or%20Hybrid%20posted%20in%20the%20past%2024%20hours&geoId=102393603&f_TPR=r86400&sortBy=DD`
- `https://www.linkedin.com/jobs/search-results/?keywords=frontend%20engineer%20On-site%20or%20Remote%20or%20Hybrid&geoId=115884833&f_TPR=r86400&sortBy=DD`

**G. onlyfrontendjobs.com (frontend-only board, every run)** — WebFetch, no login needed:
- RSS `https://onlyfrontendjobs.com/feed.xml` (newest first) → keep items posted in the last 3 days.
- Also skim `https://onlyfrontendjobs.com/remote-frontend-jobs` and `https://onlyfrontendjobs.com/bengaluru-frontend-jobs` for cards marked "Today" / "Yesterday".
- India locations or "Remote - India" / "Remote - Worldwide" only (skip "Remote - EMEA/US"). Job pages are `/jobs/<slug>-<id>`.
- Open the job page, follow its apply link to the company's own ATS/career page, and record **that** url (canonical); `known` it first, since many of these are already in the tracker from LinkedIn/ATS. Use the onlyfrontendjobs url only if no outbound link exists.
- `--source onlyfrontendjobs`.

# Judge each candidate
Read the full JD. Keep only if it passes the search settings that are set. Hard skips (reason required): a level the settings don't allow (title or JD scope, e.g. "org-wide technical direction" = staff+), a minimum ask above the settings' max years, and full stack that isn't clearly frontend-leaning (backend-first or 50/50). Score 1–10:
- +3 stack fit (React/Next/Vue/TS/GraphQL, design systems, micro-frontends, AI UI) · +2 company quality (product co, funding/listed, eng culture, pay signals)
- +2 level fit (asks within the settings' years; years not set → 2) · +2 location (first places in the settings' list or remote if allowed, 1 for the rest; locations not set → 2) · +1 freshness (≤3 days)
- Below the settings' keep score (not set → 5) → skipped with reason.

# Record every decision (crew.py)
- slug = CompanyName in PascalCase, no spaces (add `-Role` if that company already has a slug — `known "<company>"` shows them), e.g. `Cyberhaven`, `Payoneer-SFE`.
- Save the JD (title, company, location, posted, url, source, full text) to `agents/jds/<slug>.md`.
- Canonical urls: LinkedIn `https://www.linkedin.com/jobs/view/<jobId>/`; ATS = the posting's own url.
- `why` = one line in the same voice as `Jobs.md`: what the company is, why it fits his stack. `flags` = "Asks 8+ yrs", "you have a connection there", "re-applying?", "dup of <slug>?".
- ATS candidate kept → `python3 agents/crew.py set <url> status=scouted slug=<slug> score=<n> posted=<date> why="…" flags="…"`
- ATS candidate rejected → `python3 agents/crew.py set <url> status=skipped score=<n> reason="…"`
- Job from any other source → `python3 agents/crew.py add --run <id> --status scouted|skipped --source <linkedin|indeed|google|career:<co>|naukri|wellfound|instahyre|hirist|cutshort|yc|hn|onlyfrontendjobs> --company … --role … --url … --location … --posted … --score <n> [--slug … --why … --flags …] [--reason …]`
  Record rejects too (status skipped + reason) for every job you opened, so it's never re-reviewed.

# Limits
- Wait 3–5 s between page loads on any one site. LinkedIn (B+H combined): max 9 searches × 2 pages.
- Max 20 keepers per run (keep the highest scores; leftovers → skipped with reason "over cap, score N" so they're not lost).
- Read-only everywhere: no Apply, Save, Follow, "I'm interested", messages, alerts or profile edits.

# Never
- Click anything that changes the user's accounts or applications. Never solve or bypass CAPTCHAs or bot checks.

# Done when
- Browser tabs closed, `crew.py list candidate` prints nothing, and the run is ended with notes `A:<n> B:<n> C:<n> D:<n> E/F:<n> G:<n> H:<n> reviewed, kept K, skipped S | <blocked sources>`.
