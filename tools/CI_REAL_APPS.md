# Testing click targeting on real apps (GitHub Actions)

The `real-apps` workflow runs on a Windows runner, so nothing gets installed on your own PC.

**Run it:** Actions tab -> `real-apps` -> *Run workflow* (options: include heavy apps, or capture only some ids).
It also runs weekly, and on pushes that touch the click code or these tools.

**What it does**
1. `tools/ci_install_apps.py` installs the Chocolatey apps listed in `tools/ci_apps.json`.
2. `tools/ci_capture_apps.py` launches each app, waits for its window, saves the real UI Automation tree
   plus a screenshot (each app isolated in its own process with a timeout).
3. `tools/eval_capture_robustness.py` replays those trees through `app_control.resolve_target()` with sloppy
   descriptions (filler words, a typo, a missing word) and reports correct / wrong / missed per app.
4. `tests/e2e_windows` does one real click/type into Notepad through pywinauto (best effort).

**Read the results:** the job summary has two tables (what was captured, how matching did); the e2e step's result is in its log. The
`real-app-captures` artifact has every tree (`<app>.json`), screenshot (`<app>.png`), `eval.json`, `eval.md`.

**Add or fix an app:** edit `tools/ci_apps.json` only. A row marked `skipped: exe not found` usually means a
wrong Chocolatey package name or install path; `no_window` lists the window titles it did see, so fix `title_regex`.

**Limits (important)**
- The trees are real, the descriptions are synthetic: this measures robustness and name collisions, not how people
  actually speak. Human phrasing still needs `tools/capture_uia.py label`.
- Runner images are Windows Server: some consumer apps (Store apps, parts of Settings) may be missing or look different.
- Informational for now: no baseline exists, so nothing fails on a low score. Once a baseline is recorded,
  `eval_capture_robustness.py --max-wrong-rate` can gate it.

## Testing on your own apps: `clicktest`

```powershell
.\clicktest add     # type what you would say, then hover over the target (don't click)
.\clicktest         # replay every saved phrase and print the result
```

Phrases collect in `uia_captures/labels.jsonl`; each distinct screen is saved once, and nothing is recorded
unless you add a phrase. `history.log` keeps one line per run. The folder is ignored by git: the screens hold
on-screen text, so read them before sharing. `--skip-app outlook.exe` never records that app.

The report also shows `tools/general_matcher.py`, an experimental fallback that TOKI itself does not use yet.
