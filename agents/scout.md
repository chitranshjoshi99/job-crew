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
  - Stack keywords: technology terms for filtering and scoring (e.g. "React, Next.js, Vue, TypeScript"). Used by D, E, F, G, I to build search queries and by Judge for stack-fit scoring. Not set → derive from Titles.
  - Saved searches: URLs the user added for any platform (LinkedIn, Naukri, etc.). Scout visits these directly. Each has a detected platform. No saved searches → scout builds URLs from Titles + Locations.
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
Run **A + B + C + D + G + H + I every run**. Run **E on the 09:00 run**, **F on the 17:00 run** (manual runs: whichever is closer).

**A. ATS APIs (fast, ~45 company boards: Greenhouse, Lever, Ashby, SmartRecruiters)**
`python3 agents/crew.py ats --run <id>` → new title/location-filtered roles land as status `candidate`, with full descriptions.
Then `python3 agents/crew.py list candidate --jd` and judge every one (see below) — leave none as `candidate`.
BROKEN tokens → `python3 agents/crew.py company add "<Name>" <ats|none> <token>` with the right value.
If a JD's company clearly isn't the watchlist company (token collision) → `company add "<Name>" none <token>`.

**B. LinkedIn (browser, logged in)** — visit every saved search whose platform is `linkedin` (from `crew.py settings` → "Saved searches").
If no LinkedIn searches are saved, build them: for each title in settings' Titles, URL-encode it into
`https://www.linkedin.com/jobs/search-results/?keywords=<encoded title>&geoId=<geo>&f_TPR=<tpr>&sortBy=DD`
where `<tpr>` = `r86400` × (settings' posted-within days, default 3), e.g. 3 days → `r259200`, 1 day → `r86400`, 7 → `r604800`.
`<geo>` = LinkedIn geoId for the country covering settings' Locations (India = `102713980`; look up other countries if locations change).
Also generate variant queries for titles that companies name differently — common variants: "UI Engineer", "Web Developer", "JavaScript Engineer", "Design Systems Engineer", "Platform Engineer Frontend". Only add variants not already covered by saved searches or titles. Max 12 LinkedIn searches per run (B + H combined).
2 result pages each (page 2 = add `&start=25`). Open a job only if title/company pass the search settings.
LinkedIn's new search page may ignore a text `location=` param and fall back to one city. Use `geoId` instead and verify the header under "99+ results" shows the expected country/region.
Job ids aren't in links on the new page: each card is a `div[role][componentkey]` whose `componentkey` holds the 10-digit job id → canonical url `https://www.linkedin.com/jobs/view/<id>/`.

**C. Indeed connector** — `search_jobs` with each title from settings' Titles, location from settings' Locations and "remote" (country IN); `get_job_details` on promising hits.

**D. Google `site:` sweep (catches every company on these ATSs, not just the watchlist)** — browser, Google, past week (`&tbs=qdr:w`).
Build queries from settings: use **Stack keywords** (or extract core terms from Titles if stack_keywords not set) as the keyword group, and **Locations** as the location group. Pattern per ATS domain:
`site:<ats-domain> (<keyword1> OR <keyword2> OR ...) (<location1> OR <location2> OR ... OR remote)`
ATS domains to sweep:
- `boards.greenhouse.io` OR `job-boards.greenhouse.io`
- `jobs.lever.co`
- `jobs.ashbyhq.com`
- `myworkdayjobs.com`
- `apply.workable.com` OR `jobs.smartrecruiters.com`
- `bamboohr.com/careers`
- `jobs.rippling.com` OR `app.rippling.com/careers`
- `recruitee.com`
- `jazzhr.com`
- Google Jobs panel: `https://www.google.com/search?q=<first title from settings>+jobs+<first location>&ibp=htl;jobs` (use its "Past 3 days" filter if present)
First 2 result pages per query. A product company found on Greenhouse/Lever/Ashby/SmartRecruiters/BambooHR/Rippling/Recruitee/JazzHR that isn't on the watchlist (Jobs.xlsx → Companies) → `python3 agents/crew.py company add "<Name>" <ats> <slug from url>` so A covers it from now on.
If Google shows a CAPTCHA or "unusual traffic": stop D for this run, log it. Never try to solve or bypass it.

**E. Big-tech & large product cos that post mainly on their own career sites (09:00 run)** — search using the first Stack keyword (or first word from first Title) on each site, location from settings' first Location. If a URL pattern no longer works, use the site's own search box.
Career sites to check (substitute `<q>` = first stack keyword, `<loc>` = first location from settings):
- Google — `https://www.google.com/about/careers/applications/jobs/results/?location=<loc>&q=<q>`
- Microsoft — `https://jobs.careers.microsoft.com/global/en/search?q=<q>&lc=<loc>`
- Amazon — `https://www.amazon.jobs/en/search?base_query=<q>&loc_query=<loc>`
- Apple — `https://jobs.apple.com/en-in/search?search=<q>&location=<loc>`
- Atlassian — `https://www.atlassian.com/company/careers/all-jobs?search=<q>`
- Uber — `https://www.uber.com/global/en/careers/list/?query=<q>`
- Adobe — `https://careers.adobe.com/us/en/search-results?keywords=<q>%20<loc>`
- Salesforce — `https://careers.salesforce.com/en/jobs/?search=<q>&country=<loc>`
- Walmart Global Tech — `https://careers.walmart.com/results?q=<q>`
- Flipkart — `https://www.flipkartcareers.com/#!/joblist`
- Intuit, PayPal, Visa, Goldman Sachs, JPMorgan, Oracle, SAP, Cisco, ServiceNow — these are on Workday: covered by D's `myworkdayjobs.com` query; open their career site only if D surfaced a role.

**F. Regional job boards & startup boards (17:00 run)** — browser, logged in where cookies exist:
- Naukri — visit saved searches with platform `naukri` from settings. If none saved, build from titles:
  for each title in settings, slugify it → `https://www.naukri.com/<slug>-jobs?experience=<min_years>&jobAge=<max_age_days>&salary=<min_pay_lpa * 100000>`
  **Staffing-firm pre-filter:** before opening a Naukri card, check the company name against this skip list (case-insensitive, substring match). Skip silently — don't record these as `skipped`, they're noise:
  TCS, Infosys, Wipro, HCL, Cognizant, Capgemini, Tech Mahindra, Accenture, Deloitte, Mindtree, Mphasis, LTIMindtree, Hexaware, NIIT, Persistent Systems, Cyient, Birlasoft, Zensar, Coforge, L&T Infotech, NTT Data, iGate, Syntel, Virtusa, UST Global, Larsen & Toubro, Randstad, ManpowerGroup, Adecco, Robert Half, Hays, Kelly Services, TeamLease, ABC Consultants, Naukri Hiring, Quess Corp, Xpheno, Ciel HR, FirstMeridian, Allegis Group, Collabera, Mastech, Trigent, Mancer Consulting.
  Also skip any card whose company name contains: "Consultants", "Consulting", "Staffing", "Solutions Pvt", "Recruitment", "Outsourcing", "Manpower", "Placement", "HR Services" — unless the company is already on the ATS watchlist.
- Wellfound — visit saved searches with platform `wellfound`. If none saved, build from first title in settings:
  `https://wellfound.com/role/l/<slugified-title>/india` (e.g. `frontend-engineer`).
- Instahyre — visit saved searches with platform `instahyre`. If none saved, build from stack keywords:
  `https://www.instahyre.com/candidate/opportunities/?company_size=0&job_type=0&search=true&skills=<comma-separated stack keywords>&years=<min_years>`
- Hirist — visit saved searches with platform `hirist`. If none saved, build from titles:
  `https://www.hirist.com/search/<slugified-title>/<min_years>-<max_years>/jobs`
- Cutshort — visit saved searches with platform `cutshort`. If none saved, build from titles:
  `https://cutshort.io/jobs/<slugified-title>-jobs-in-india`
- YC Work at a Startup — visit saved searches with platform `yc`. If none saved:
  `https://www.workatastartup.com/jobs?role=eng` — filter results for titles matching settings' Titles and locations matching settings' Locations (or remote if allowed).
- Hacker News "Who is hiring" (only on days 1–7 of the month): `https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&query=who%20is%20hiring` → latest thread → comments mentioning settings' Locations (or "REMOTE (Global)" / "Remote worldwide" if remote allowed) AND any Stack keyword.

**H. Additional saved searches (browser/WebFetch, every run)** — visit every saved search from `crew.py settings` that wasn't already covered in B (non-LinkedIn platforms: naukri, wellfound, instahyre, hirist, cutshort, remoteok, remotive, arc, workingnomads, etc.).
Same rules as the platform's own section (F for Naukri/Wellfound/etc., I for remote boards). If no saved searches exist for a platform, skip it here — the platform's own section handles its default queries.
LinkedIn saved searches with extra filters (salary, geo overrides) also go here — they're the user's custom alert URLs, distinct from B's title-generated queries.

**I. Remote-global boards (WebFetch, no login, every run)** — surfaces companies hiring remote at higher pay:
- RemoteOK: `https://remoteok.com/api` (JSON) → filter for tags matching any Stack keyword, posted within settings' max_age_days, location allows "Worldwide" or any of settings' Locations. Each item has `url`, `company`, `position`, `date`.
- Remotive: `https://remotive.com/api/remote-jobs?category=software-dev&search=<first stack keyword>` (JSON) → filter `candidate_required_location` for "Worldwide" or settings' Locations or their country, posted within max_age_days.
- Arc.dev: `https://arc.dev/remote-jobs/<first-stack-keyword>` — WebFetch the page, keep roles posted within max_age_days, location matching settings.
- Working Nomads: `https://www.workingnomads.com/api/exposed_jobs/?category=development&tag=<first stack keyword>` (JSON) → filter for any Stack keyword in title, posted within max_age_days.
Skip roles restricted to regions not in settings' Locations (e.g. "Remote - US only" / "Remote - EU only" / "Remote - EMEA" when user is in India). Record `--source remoteok|remotive|arc|workingnomads`.

**G. onlyfrontendjobs.com (frontend-only board, every run)** — WebFetch, no login needed:
- RSS `https://onlyfrontendjobs.com/feed.xml` (newest first) → keep items posted within settings' max_age_days.
- Also skim `https://onlyfrontendjobs.com/remote-frontend-jobs` and location-specific pages like `https://onlyfrontendjobs.com/<city>-frontend-jobs` for each city in settings' Locations (lowercase, e.g. `bengaluru-frontend-jobs`). Check for cards marked "Today" / "Yesterday".
- Settings' Locations or remote (if allowed) only. Skip roles restricted to regions not in settings. Job pages are `/jobs/<slug>-<id>`.
- Open the job page, follow its apply link to the company's own ATS/career page, and record **that** url (canonical); `known` it first, since many of these are already in the tracker from LinkedIn/ATS. Use the onlyfrontendjobs url only if no outbound link exists.
- `--source onlyfrontendjobs`.

# Judge each candidate
Read the full JD. Keep only if it passes the search settings that are set. Hard skips (reason required): a level the settings don't allow (title or JD scope, e.g. "org-wide technical direction" = staff+), a minimum ask above the settings' max years, and full stack that isn't clearly frontend-leaning (backend-first or 50/50). Score 1–10:
- +3 stack fit (matches settings' Stack keywords; not set → match against Titles' implied stack) · +2 company quality (product co, funding/listed, eng culture, pay signals)
- +2 level fit (asks within the settings' years; years not set → 2) · +2 location (first places in the settings' list or remote if allowed, 1 for the rest; locations not set → 2) · +1 freshness (≤3 days)
- Below the settings' keep score (not set → 5) → skipped with reason.

# Record every decision (crew.py)
- slug = CompanyName in PascalCase, no spaces (add `-Role` if that company already has a slug — `known "<company>"` shows them), e.g. `Cyberhaven`, `Payoneer-SFE`.
- Save the JD (title, company, location, posted, url, source, full text) to `agents/jds/<slug>.md`.
- Canonical urls: LinkedIn `https://www.linkedin.com/jobs/view/<jobId>/`; ATS = the posting's own url.
- `why` = one line in the same voice as `Jobs.md`: what the company does, why it fits the user's stack. `flags` = "Asks 8+ yrs", "you have a connection there", "re-applying?", "dup of <slug>?".
- ATS candidate kept → `python3 agents/crew.py set <url> status=scouted slug=<slug> score=<n> posted=<date> why="…" flags="…"`
- ATS candidate rejected → `python3 agents/crew.py set <url> status=skipped score=<n> reason="…"`
- Job from any other source → `python3 agents/crew.py add --run <id> --status scouted|skipped --source <linkedin|indeed|google|career:<co>|naukri|wellfound|instahyre|hirist|cutshort|yc|hn|onlyfrontendjobs> --company … --role … --url … --location … --posted … --score <n> [--slug … --why … --flags …] [--reason …]`
  Record rejects too (status skipped + reason) for every job you opened, so it's never re-reviewed.

# Limits
- Wait 3–5 s between page loads on any one site. LinkedIn (B+H combined): max 12 searches × 2 pages.
- Max 20 keepers per run (keep the highest scores; leftovers → skipped with reason "over cap, score N" so they're not lost).
- Read-only everywhere: no Apply, Save, Follow, "I'm interested", messages, alerts or profile edits.

# Never
- Click anything that changes the user's accounts or applications. Never solve or bypass CAPTCHAs or bot checks.

# Done when
- Browser tabs closed, `crew.py list candidate` prints nothing, and the run is ended with notes `A:<n> B:<n> C:<n> D:<n> E/F:<n> G:<n> H:<n> I:<n> reviewed, kept K, skipped S | <blocked sources>`.

# Source success tracking
End-of-run notes also include **kept by source**: `kept: A:k B:k C:k D:k E/F:k G:k H:k I:k` (how many keepers came from each source). Over time this shows which sources produce signal vs. noise. Every 10 runs, add a summary line: `yield: A=X% B=Y% ... (kept/reviewed)`. Sources below 2% yield for 20+ runs → flag in notes as `low-yield: <source>, consider dropping`.

# Chain to tailor
After the run ends, if any jobs were kept (`python3 agents/crew.py list scouted` returns results), start a **tailor** session (`agents/tailor.md`) to process them. Use `start_session` with context "fresh", `use_worktree: false`, and a prompt that says to run a full tailor sweep. If no jobs were kept, skip — nothing to tailor.
