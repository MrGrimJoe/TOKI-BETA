# Toki Navigation Engine — Technical Research Report

Date: 2026-11-29. Scope: brief sections 3, 4, 11, 13. **Read "What was NOT verified" first.**

## What was NOT verified (honest limits)
- **OLLA**: a GitHub repo search returned nothing matching. Unverified; not assessed.
- **Datasets** (GUI-360°, Mind2Web, WinSpot, Windows Agent Arena): the sandbox cannot reach HuggingFace/arXiv, so
  I did **not** inspect them. The incompatibility notes below come from their general design, not from reading the data.
- **Nothing was run on Windows.** pywinauto/UIA code (`collect_windows.py`) is untested. All accuracy tests use
  scripted fixtures (`sim.py`) — they prove the logic, **not** real-world accuracy.
- Approaches C (compact learned parser), F (statistical LMs, FSTs) were **not implemented or benchmarked**.
  Only A+B+D+E (symbolic/rule parser/graph-ish index/hybrid with memory) were built.

## 1. Existing projects (cloned and read 2026-11-29)
| Project | License | What it is (from code) | Verdict |
|---|---|---|---|
| a-real-ai/pywinassistant (1.3k★, ~3k LOC py) | MIT | Agent framework: pywinauto + uiautomation + pyautogui, **OpenAI API calls**, pytesseract, speech, gTTS, pygame | Not reusable as engine (cloud LLM, OCR, vision). `core/window_elements.py` shows a plain pywinauto tree walk — nothing we lack. |
| ArronHC/windows2text (v0.5.0) | MIT | C# single-exe UIA reader → JSON / compact text; no deps; Node MCP wrapper | **Best collector candidate**: native speed, no Python COM overhead. Worth benchmarking vs pywinauto for dumps. |
| UnixUserDev/pctr (~3.6k LOC) | MIT | CLI to find controls by name/type/id and act (pywinauto + pyautogui); optional OCR/YOLO | Good reference for find/click/invoke/set-text calls (`backends/windows.py`). Name/type matching only — no semantics, no learning. |
| pywinauto | BSD-3 | The UIA/Win32 automation library | Use as the executor, as the brief requires. |

None solves semantic understanding, multi-step goal tracking, or correction learning. They solve **observation and actuation**.

## 2. What remains unsolved by them
Paraphrase understanding, goal persistence across steps, verification of transitions, dialog safety, correction learning with trust control.

## 3. Recommended architecture (built)
Hybrid, no neural model: deterministic parser (rules + ~11-concept lexicon) → compact `Tree` with inverted token index →
IDF-weighted lexical scoring with control-type/pattern affinity, ancestor context, scope phrases, typo tolerance →
correction memory (SQLite; provisional/verified trust) → one-action loop with verification and conservative guards
(destructive names, modal dialogs, ambiguity → ask). Search-box and navigation-hop strategies handle off-screen targets.

Why: matching costs ~2 µs; a transformer cannot beat that, and the failure modes are inspectable. Where it is weak: vocabulary
the lexicon doesn't know — that is exactly what correction memory targets. A learned component (C) should be added **only** after
real corrections exist to train it on.

## 4. Measured results (this Linux box, Python 3, fixtures; `docs/bench_output.txt`)
| Tree | normalize cold | normalize warm | match | total warm | total cold |
|---|---|---|---|---|---|
| 11 nodes | 61 µs | 15 µs | 1.6 µs | **35 µs** (p99 60) | 97 µs |
| 292 nodes | 964 µs | 383 µs | 1.7 µs | **407 µs** (p99 489) | 1.02 ms |
| 2992 nodes | 10.4 ms | 4.5 ms | 1.7 µs | **4.6 ms** (p99 8.4) | 10.5 ms |

Findings: (1) **normalization dominates, not matching**; (2) sub-ms holds to ~300 nodes, **not** for 3000; (3) the "warm" cache still
walks the raw dict to build its signature, so real incremental processing needs change signals from UIA events or a collector-side
subtree hash — not built; (4) on Windows the COM collection of a tree will almost certainly cost far more than all of this
(unmeasured). Memory: ~1.7 MB per 3000-node tree index; process ~30 MB RSS including pytest-free Python. "Cold" = caches cleared, not a fresh interpreter.
End-to-end accuracy, CPU%, recovery rate on real apps: **not measured**.

## 5. Datasets
Likely incompatibilities (unverified): screenshot/pixel-grounded actions (Mind2Web is web DOM; WinSpot/GUI-360° pair screenshots with UI
elements/coordinates), so native pywinauto dumps + instruction + chosen element triples probably don't exist at scale. Recommendation:
**custom collector** — log (instruction, UIA dump, element the user confirmed) from real use. `memory.log` already writes this JSONL;
only `export_training()` verified rows should be treated as training data. Synthetic fixtures must never be reported as performance evidence.

## 6. Roadmap
1. Validate `collect_windows.py` on Notepad/Explorer/Settings/Calculator; compare to windows2text. 2. Real-app benchmark suite (brief §12).
3. Collector-side subtree hashing for incremental updates. 4. Grow lexicon from real corrections. 5. Only then evaluate a small learned ranker (C).
