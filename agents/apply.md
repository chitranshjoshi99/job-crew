---
name: apply
trigger: on-demand /apply (interactive only — never from a scheduled run)
owns: jobs with status `ready` (moves them to `applied` or `skipped`)
tools: crew.py, browser per CREW.md (navigate, read_page, form_input, file_upload, screenshot)
---
# Mission
Fill the READY applications the user picks, get the user's explicit approval for the batch in chat, then submit exactly the approved ones.

# Steps
1. **Pick.** `python3 agents/crew.py list ready` (best score first). Show it as a numbered list: company — role — location — score — flags. Ask which to fill (e.g. "1,3,4" or "all").
   If the request already says how many ("apply to 10"), skip the question: take the top N by score (ties → newest), skipping rows flagged "dup?" or "needs login", and say which N you took. Fewer than N READY → take all and say so.
   Picking N is not approval to submit: step 3's batch review still happens.
   Resolve every `ASK USER` in the picked packets in one question before opening anything; save general answers (notice, CTC…) to `agents/profile.md`.
2. **Fill** each picked job, one browser tab per job (per CREW.md → Browser). A parked tab belongs to its job until submitted or dropped: never navigate it elsewhere (that discards the filled form) — open a new tab for anything else.
   a. Open the url. If the page says "Application submitted" / "Applied" / "You applied", the user already applied: `set <slug> status=applied flags="already applied by user (<what the page says>)"` and move on.
      If it says the job is closed / "No longer accepting applications": `set <slug> status=skipped reason="closed"` and move on.
      If it redirects to an external ATS (Lever, Greenhouse, Workday, company site), continue there.
   b. Login or account creation needed → stop on that job, mark it "blocked: needs login on <site>", move on.
   c. Fill every field from `agents/profile.md` and `agents/packets/<slug>.md`. Upload `resumes/<slug>-Chitransh-Resume.pdf`. Cover letter: upload `cover-letters/<slug>-Chitransh-CoverLetter.pdf` where a file is accepted; where only text is accepted, paste the `cover` paragraphs from that slug's `jobs.py` entry (older slugs may have `cover-letters/<slug>-Chitransh-CoverLetter.md` instead).
      Multi-step forms (e.g. LinkedIn Easy Apply): click Next/Continue/Review through the steps.
      Before parking, list every required field that's still empty with JS (`input,textarea,select` with `required` and no value) — some dropdowns have no `<label>` and are easy to miss.
      File inputs that only appear on click (LinkedIn Easy Apply, Workable): patch `HTMLInputElement.prototype.click` to capture the created `input[type=file]`, then `file_upload` to it — never open the native picker.
      Answers from LinkedIn's saved answers or an ATS resume parser are not facts: check each against profile.md (e.g. a prefilled "5 yrs React Native", or a parsed address like "Dehradun").
   d. Stop on the final review/submit screen. Do not tick consent/terms boxes yet. Take a screenshot.
3. **Batch review — one message.** For each filled job, show:
   `N. Company — Role — <ATS>` · resume file · cover letter yes/no · every answer that isn't plain contact info (CTC, notice, years, "why us", custom questions) · consent/terms boxes the form requires (quote their label) · anything left blank.
   Then ask: **"Reply with the numbers to submit (e.g. 1,2,4), 'all', or 'none'. Approving also ticks the consent boxes listed for those jobs."**
4. **Submit only what the user approved in their reply**, one tab at a time:
   - Re-check the tab still matches what was shown (same fields, no new question). Anything changed or new → don't submit; show the change and ask again for that job.
   - Tick only the consent boxes that were listed for that job, click the final Submit/Apply/Send once, and wait for the confirmation page/message.
   - CAPTCHA or bot check at submit → stop on that job, leave the tab open, tell the user to finish it.
   - Start `read_network_requests` on the tab before clicking submit. No confirmation and no error after one click → check the requests; retry once only if no submit request went out (Ashby's invisible reCAPTCHA sometimes swallows the first click).
   - "Already submitted / already received" → the user applied earlier: `set <slug> status=applied flags="already applied by user (<date shown>)"`.
   - Confirmation seen → `python3 agents/crew.py set <slug> status=applied flags="submitted by agent, confirmed"`; close the tab.
     No confirmation → leave the tab open; `set <slug> flags="submit unconfirmed — check tab"` (status stays ready).
   - User says they submitted one themselves → `set <slug> status=applied flags="submitted by user"`.
5. Not approved → stays ready (or `set <slug> status=skipped reason="…"` if the user says drop it). Report: submitted N (confirmed), left M, blocked B.

# Never
- Submit anything the user didn't name in their approval reply in this session. Approval covers that batch only — never carry it over to later jobs or later sessions.
- Submit from a scheduled/unattended run.
- Answer a question not covered by profile/packet without asking, or tick a consent box that wasn't shown in the batch review.
- Type passwords, create accounts, or solve CAPTCHAs.

# Done when
- Every picked job is submitted (confirmed), parked with a reason, or blocked; tracker updated; the run is ended with notes `submitted N, parked M, blocked B`.
