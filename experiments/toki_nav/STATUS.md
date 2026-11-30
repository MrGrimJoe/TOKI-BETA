# STATUS

## 2026-11-30 — first run on real Windows (CI)
* `smoke_windows.py` (workflow `toki-nav`) drives Notepad, Calculator and Paint: the UIA driver works; 27–85 nodes read
  in 0.07–0.23 s. Typing, opening Notepad's File menu, the save dialog and closing windows behaved.
* The engine now waits up to 1 s before judging an action, so a merely slow window isn't pressed again. Invoking
  Notepad's title-bar Close with unsaved text does nothing at all, so the one fallback physical click stays (removing
  it broke "close notepad" in the next run).
* Still failing there: "click seven" / "click plus" (the buttons are named "7" and "Add") and "open the file menu" in
  Paint (the button is "File tab").

## 2026-11-29 — four wrong-click bugs fixed
* "close the tab/sidebar" no longer closes the window; with nothing matching it reports `no_match`.
* A window close is sent once (title-bar Close, else `close_window`); no repeats, no moving on to another Close button.
* Lexicon cut to words that name the same control (store≠save, sleep≠power, mute≠volume, upgrade≠update ...).
* The destructive check now also covers navigation "hops", and a request must use the same destructive word as the target.
* Trade-off: paraphrases that relied on the removed synonyms now report `no_match` until taught. "close <document or page name>"
  closes nothing unless the name is the app's own (last part of the window title).
* Still fixtures only; the Windows driver has never been run.

## 2026-11-29 — initial research + prototype
**Done**: research report (`docs/RESEARCH.md`); parser, normalizer, matcher, correction memory, engine, fixtures, benchmark; 36 tests passing (Linux, fixtures only).
**Bugs found by tests and fixed this session**: memory-taught navigation never completed; vanished window (Close click) judged "unverified"; close ambiguity between title-bar and tab Close (now prefers title bar).
**Known gaps / not done**
- Windows path only smoke-tested (`collect_windows.py`); no real-app benchmark; accuracy numbers do not exist yet.
- Large trees (3000 nodes) ≈ 4.6 ms warm / 10 ms cold, dominated by normalization; true incremental updates not implemented.
- Fixture search only matches page titles, so "disable do not disturb" from Settings home returns `no_match` (sim limitation, but also shows the hop/search strategy depends on the app's own search).
- Lexicon is tiny (7 concepts).
- Interaction log has no rotation yet; modal detection on Windows is a guess (`#32770`/is_dialog).
- Approaches C and F (learned/statistical) not evaluated; datasets not inspected (no network access).
**Windows validation (next)**: run collector on Notepad/Explorer/Settings/Calculator; compare to windows2text; measure real dump latency.
