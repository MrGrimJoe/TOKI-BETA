# PRIORITY — fast path, no fluff

Rule: don't re-test what's already verified. Only chase real open gaps. Full detail is in STATUS.md; this file is just the sprint list.

**Last re-verified live against the current code (BETA 0.3.70, with `TOKI_ROUTER=kg` the default).** The previous version of
this file dated from BETA 0.3.49 and listed four "real bugs"; all four were re-checked and none is open any more (below).

## ✅ Verified fixed since the BETA 0.3.49 list

- **"find files named report"** → `FIND_FILES` (was mis-firing to `FIND_DUPLICATE_FILES`).
- **"update the date to tomorrow"** no longer silently reads the date: the new router asks ("what's today's date?") instead of dispatching
  `GET_DATE`, and the library resolves it to `Set-Date -Date tomorrow`, which is rated destructive and needs admin, so the app's WCL eligibility gate never auto-runs it. **"what is tomorrow's date"**
  → `GET_DATE` with a day offset (`TimeAPI.get_date(day_offset)`). There is still no app-level `SET_DATE` intent, by choice.
- **"kill chrome" / "stop chrome" / "close chrome"** → `KILL_PROCESS` on the new router (the old router still asks for "stop chrome").
- **"bitlocker" vs "bit locker"** both resolve to `BitLocker Status` through the library resolver.
- Still fixed from the earlier list: "show contents of report.txt" → `READ_FILE`; "what is the scheduled task" → `LIST_SCHEDULED_TASKS`.

## 🔴 Open, in order

1. **Nothing here has been used on real prompts yet.** The new router and library resolver are the default now and pass every automated check,
   but no real person's prompts went through them. Run for a while, then look at `TOKI_ROUTER=shadow` + `python -m toki_kg.shadow_report` (old
   router answers, disagreements are logged) to see where the two differ on real input. Real and voice prompts are the biggest unmeasured area
   (only simulated typos / voice noise so far: 72% typo and 82% voice-noise keep rates, 0.5% wrong command).
2. **The first GitHub Actions run** (`.github/workflows/tests.yml`) hasn't happened. A runner-only failure gets fixed or goes in
   `tests/ci_known_failures.txt` with a reason.
3. **toki_kg is only used for routing and the library.** The planner (multi-step requests with "it"/"the original", argument extraction,
   taught slang via `when I say X I mean Y`) works and is tested but the orchestrator doesn't call it; teaching a word is not reachable from the app yet.
4. **Content generation is off on purpose.** "write me a poem" makes an empty `poem.txt` and says it can't generate yet. `TOKI_GENERATION=1`
   turns the old generator back on.
5. **Weak spots the checks still show:** ontology mutation score ≈ 13% (most single aliases could be deleted without a test noticing:
   `python -m toki_kg.eval.mutation` prints the list); NL2Bash 15 of 5,321 dispatches are rule-inconsistent; Urdu is a starter pack, not support.
6. **The 4 Linux-only test failures** (`tests/ci_known_failures.txt`) need real PowerShell / LaTeX; run them on Windows to confirm they pass there.

## 🟡 Narrow by design — not gaps

- Scheduling is in-process only: it doesn't survive TOKI closing (`scheduler.py`; `SET_TIMER` uses the same engine).
- Conditionals only work for what can be read through a real PowerShell check (see `CHECKABLE_CONDITIONS` in `condition_checker.py`).

## 🟡 Unverified — needs a real Windows machine

- Live web search quality; scheduler/condition poll defaults; the app-existence fallback and macro/dictation runtime-state checks against real
  `Get-StartApps` / pywinauto calls; the new router and library resolver against the real app UI.

## NEXT

- Use it for a while, read the shadow report, fix what real prompts expose.
- Decide whether to wire the planner (multi-step + taught slang) into the orchestrator.
