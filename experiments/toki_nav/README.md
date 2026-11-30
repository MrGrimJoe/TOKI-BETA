# toki_nav — symbolic/hybrid Windows UIA navigation engine (prototype)

No LLM, no vision, no network, CPU only. Natural language + UIA control-tree dump → one verified action at a time.

```
instruction ─► lang.parse ─► Instruction(intent,target,state,payload,scope)
UIA dump ────► uia.Normalizer ─► Tree (compact nodes + inverted token index, cached)
Tree+Instruction+memory ─► match.rank ─► candidates ─► Engine: guards → action → pywinauto → re-observe → verify → loop
corrections ─► memory.Memory (SQLite alias table + JSONL log; provisional → verified)
```

## Modules
`lang.py` parser + concept lexicon · `uia.py` normalizer/cache · `match.py` ranking · `memory.py` corrections ·
`engine.py` loop/verify/correct · `sim.py` scripted fixture apps · `collect_windows.py` pywinauto driver (smoke-tested in CI only) · `bench.py`.

## Use
```python
from toki_nav import Engine, Memory
from toki_nav.collect_windows import PywinautoDriver      # Windows only, smoke-tested in CI
eng = Engine(PywinautoDriver(".*Settings"), Memory("toki.db", log_dir="logs"))
r = eng.run("turn off app notifications")                 # r.status: done|no_match|ambiguous|needs_user|needs_confirmation|failed
eng.correct("No, I meant focus")                           # or eng.correct(node_index=17)
```
Driver contract: `observe() -> raw dict | None`, `perform(action, node, payload) -> bool`; actions: invoke, select, toggle, expand, click, set_text, close_window.

## Behaviour guarantees (tested on fixtures)
"close" closes the window only when the window (or nothing) is named, presses that one button (plus one real click if nothing at all happens); "close the sidebar/tab"
only presses a Close belonging to that thing · related words (sleep/power, store/save) are not synonyms ·
Ambiguity → asks, not guesses · unexpected dialogs → `needs_user` · destructive-looking targets, including ones reached
on the way to another page → `needs_confirmation` ·
no match → reports, does nothing · silent Invoke failure → retries with click · corrections persist across restarts,
are validated against the preserved observation, start provisional (exact phrase only), become verified after 2 corrections or 1 + 2 successes,
and are bounded (500 aliases/app).

## Test / bench
`pip install pytest && python -m pytest -q tests` · `python bench.py`

## Limits
See `docs/RESEARCH.md` ("What was NOT verified") and `STATUS.md`.
