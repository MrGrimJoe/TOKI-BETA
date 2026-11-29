# STATUS

## 2026-11-29 — initial research + prototype
**Done**: research report (`docs/RESEARCH.md`); parser, normalizer, matcher, correction memory, engine, fixtures, benchmark; 36 tests passing (Linux, fixtures only).
**Bugs found by tests and fixed this session**: memory-taught navigation never completed; vanished window (Close click) judged "unverified"; close ambiguity between title-bar and tab Close (now prefers title bar).
**Known gaps / not done**
- Windows path untested (`collect_windows.py`); no real-app benchmark; accuracy numbers do not exist yet.
- Large trees (3000 nodes) ≈ 4.6 ms warm / 10 ms cold, dominated by normalization; true incremental updates not implemented.
- Fixture search only matches page titles, so "disable do not disturb" from Settings home returns `no_match` (sim limitation, but also shows the hop/search strategy depends on the app's own search).
- Lexicon is tiny (11 concepts); `do not disturb` tokenizes oddly because "disturb" maps to *notification*.
- Interaction log has no rotation yet; modal detection on Windows is a guess (`#32770`/is_dialog).
- Approaches C and F (learned/statistical) not evaluated; datasets not inspected (no network access).
**Windows validation (next)**: run collector on Notepad/Explorer/Settings/Calculator; compare to windows2text; measure real dump latency.
