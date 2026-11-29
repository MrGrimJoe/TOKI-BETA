# toki_kg — TOKI's own knowledge graph, reasoner and argument extractor

Pure Python (stdlib only; `hypothesis` is needed only to run the property tests). No model, no network, no Kùzu
(archived Oct 2025). Given a message it decides **what** to do (dispatch / ask / miss), **with which arguments**
(slots), and, for several requests in one message, **in what order and with what bound to what** (plan).

> **Status:** wired into `orchestrator.py` through `bridge.py` and **active by default** (`TOKI_ROUTER=kg`): toki_kg answers first, the old
> router is the fallback, and any error inside toki_kg fails open to the old router. `TOKI_ROUTER=shadow` makes the old router answer and logs
> disagreements to `toki_shadow_log.jsonl` (`python -m toki_kg.shadow_report`); `legacy` switches toki_kg off. `assistant.router_mode` says
> which one is running. The planner (`plan.py`) is not used by the orchestrator yet: routing and the WCL resolver are. See `CHECKLIST.md`.

## Layers
| Module | Role |
|---|---|
| `graph.py`, `build.py` | typed property graph assembled from `graph_source_data/` + the data modules below |
| `ontology_extension.py` | **reviewable data**: aliases, frame patches (vetoes/alternatives), sense rules, gates, absorb sets, safety/robustness tables |
| `lang_ur.py` | Roman-Urdu / Urdu-script **starter pack** (data only) |
| `engine.py` | `Interpreter.interpret(text)` -> dispatch / ask / miss with an explainable `Trace` |
| `text.py` | tokenising, structural flags (question, how-to, deliberative, definitional, declarative…), voice-disfluency cleanup, edit distance |
| `slot_schema.py` | **reviewable data**: each command's arguments, marker cues (`to/from/called…`), kind compatibility, safety vocab, questions |
| `slots.py` | `fill(parse(text), intent, trace)`: typed mentions, joint role assignment, free-text extractors, reasoning, **validation** |
| `plan.py` | `Planner(interp).plan(text)`: splitting, discourse state, coreference ("it/there/the original"), dataflow, joint inference |
| `wcl.py` | the 1,160-command Windows Command Library, pure Python, same `resolve()` result shape as `WCLResolver` |
| `bridge.py`, `shadow_report.py` | `GraphRouter`-compatible wrapper (legacy / shadow / kg modes) and the shadow-log summary |
| `user.py` | learned personal overlay (thread-safe, corruption-safe, bounded, cached) |
| `eval/` | the test arsenal (below) |

## Using it
```python
from toki_kg import Interpreter, build_base_graph, Planner
it = Interpreter(build_base_graph())
plan = Planner(it).plan("make a folder called taxes in documents, then move receipt.pdf into it and open it")
plan.status          # ready | ask | confirm | miss
for s in plan.steps: print(s.intent, s.args, s.status, s.question)
# MAKE_FOLDER {'path': 'Documents\taxes'}
# MOVE_ITEM   {'path': 'receipt.pdf', 'dest': 'Documents\taxes'}
# OPEN_ITEM   {'path': 'Documents\taxes\receipt.pdf'}
```
Only run a plan whose `status == "ready"`. `ask` = a question is in `plan.question`; `teach` = a lesson was learned (`when I say X I mean Y`); `confirm` = a risk needs the user's OK
(protected process, system path, mass action, shell characters); `miss` = hand to Tier B / chat.

### Handler contract (what a handler must know)
* Values are **symbolic**: known folders come back as `Documents`, `Desktop`… and a located item as `Documents\a.pdf`;
  `.` means "here". Resolving them to real paths is the extractor/handler's job. Nothing is defaulted or invented.
* `extensions` keeps dots (`.pdf,.json`); `target_format` and the clipboard `extension` have none (`jpg`, `md`).
* `GET_DATE` may carry `day_offset` (`1` tomorrow, `-1` yesterday, `5` "5 days from now"). **A handler that ignores it
  will answer today's date**, so support it or strip it.
* `GENERATE_QR_CODE.content` is optional by design (falls back to the clipboard).
* `GET_TIME`/`GET_DATE` with a place ("time in dallas") come back `unsupported` -> a question, never the local time.

## Reasoning that is in the graph, not in regexes
role assignment by markers (`move A from B to C`, `to C move A`) · "from/in X" as a *location* of the item
(`Downloads\a.pdf`) · extension inheritance on rename · plural vs singular format words (`the pdfs` = a group) ·
argument evidence (`800x600`, `50%`, `top 5 processes`) · statement vs question vs deliberation (`should I delete…`) ·
descriptive third-person verbs (`Exits from process…`) · talking about the assistant (`your new name is joe`) ·
compound nouns (`expiration date`, `preparation time`) · names may contain command words (`rename x to old copy`) ·
tomorrow/yesterday as day offsets · conservative typo correction that can never drive a modifying command ·
discourse (`open chrome and search cats` = web search; `delete the original` = the copy's *source*).

## The test arsenal (`eval/`) — and why it is not just "more cases"
| Method | File | What it finds that a fixed set cannot |
|---|---|---|
| Compositional generator with ground truth + **held-out vocabulary** | `gen.py`, `eval_gen.py` | systematic leaks (courtesy glued to values, particles taken as values); separates vocabulary gaps from reasoning bugs |
| Contrastive negatives | `gen.py` | same command words that must **not** act (`should i delete x`, `i deleted x yesterday`) |
| Multi-step chains with dataflow truth | `gen.py` | coreference / "it" / "the original" bugs |
| Metamorphic relations (no labels) | `metamorphic.py` | courtesy/case/whitespace invariance, value-swap equivariance, negation, role swap, **provenance (nothing invented)** |
| Property-based fuzzing | `tests/test_toki_kg_properties.py` | crashes, slow inputs, destructive dispatch from words that contain no destructive word |
| Rates under perturbation | `robustness.py` | typo / `hey toki,` / voice-noise keep rates, and the rate of a **different** command firing |
| Frames-only self-consistency | `selfcheck.py` | routing quality with memorised-phrasing similarity switched off |
| Independent corpora | `external.py` | CLINC150 + NL2Bash: nobody here wrote or tuned them (but see CAVEATS) |
| Mutation testing of the ontology | `mutation.py` | knowledge no test would notice losing |
| Disagreement mining vs `extractor.py` | `diff_extractor.py` | bugs in *either* side on text neither was tuned on |

Run: `pytest tests/test_toki_kg*.py -q` (≈ 35 s). With corpora: `TOKI_CORPORA=/dir pytest …` (dir holds `clinc.json`, `nl.txt`; URLs in `eval/external.py`).
Others: `python -m toki_kg.eval.eval_gen 1 6 | robustness | selfcheck | metamorphic | mutation | external /dir`.

## Measured results (Linux sandbox; see STATUS.md for method and caveats)
| Measure | Result |
|---|---|
| Generator, 4 seeds, intent **and** every slot exact | 99.2–100.0% (held-out-vocabulary cases ≥ 95% enforced) |
| Contrastive negatives refused | 128/128 per seed |
| Multi-step plans fully correct | 60/60 per seed |
| Metamorphic relations | 0 violations in 12,894 checks (generated); 3 equivariance artefacts in 4,067 on your phrasing corpus |
| Typo'd variants keep result | 72.1% (wrong *different* command 0.49%) |
| `hey toki,` prefix keeps result | 100% |
| Voice-noise variants keep result | 82.5% |
| Your Tier-A phrasings, frames-only / with similarity | 72.8% / 83.5% |
| CLINC150 time / date / weather | 27 / 23 / 28 of 30 |
| CLINC150 non-TOKI utterances (5,320): intent-level false dispatch / would actually run | 87 (1.64%) / 72 (1.35%); 39 of the 87 are legitimate `SEARCH_WEB`; **destructive that would run: 0** (4 intent-level, all become questions) |
| NL2Bash (12,607 descriptions) rule-inconsistent dispatches | 11 of 5,213 |
| Mutation score | **~13% killed** — a known weak spot, see CAVEATS |

## CAVEATS (read these)
* **Tuned-on is not blind.** The generator, the robustness perturbations, and CLINC's time/date/location/volume intents and
  NL2Bash's disk-usage rule were all used to *find and fix* bugs. Their numbers are now optimistic for those areas.
  The honest independent numbers are the ones I did not fix against: CLINC's other intents (false-dispatch) and the
  frames-only 72.8%.
* **Mutation score ~13%** means most single aliases / cue markers could be deleted without any test noticing (partly real
  redundancy, partly untested vocabulary). `python -m toki_kg.eval.mutation` prints the survivors as a to-do list.
* CLINC `change_volume` 13/30 and `current_location` 15/30 are weak; absolute volume ("volume to 4") has no TOKI command.
* Roman-Urdu/Urdu is a **starter pack**, not language support.
* Typo correction is for words of ≥ 5 letters; shorter typos fall to *ask/miss*, never to a modifying command.
* Only the 74 Tier-A commands are covered, not the 1,160 WCL commands.
* `STRICT_GENERATE_FILE` (`ontology_extension.py`) is still your decision (poem/story: ask vs write a file).


## Decisions and behaviours added in round 6
* **No generator yet:** `write me a poem` -> `MAKE_FILE poem.txt` plus `step.notice` ("I can't generate content just yet..."). A named file
  wins (`write a poem called ode.txt`). Turn generation on with `TOKI_GENERATION=1` or `ontology_extension.GENERATION_AVAILABLE = True` (`generation_available()` reads both).
* **Taught slang:** `Planner.plan("when I say gronk I mean delete")` -> status `teach`. Words are replaced by their meaning before
  interpretation, so every safety rule still applies; a destructive meaning always asks first. `Interpreter.forget(word)`, `taught_slang()`.
* **Named file vs selection:** `RESIZE/CONVERT/COMPRESS_SELECTED_FILE` carry an optional `path`; **a handler must use it instead of the
  selection when it is present.**
* **`GET_DATE`** takes `day_offset` (1 = tomorrow, -1 = yesterday).
* A mention no argument used (a second quoted name, an extra file) makes the plan `ask`, never `ready`.

## Switches (environment variables)
| Variable | Values | Effect |
|---|---|---|
| `TOKI_ROUTER` | `kg` (default) / `shadow` / `legacy` | `kg`: toki_kg answers first, the old router is the fallback; `shadow`: the old router answers and disagreements are logged; `legacy`: toki_kg off |
| `TOKI_WCL` | same | the same for the Command Library resolver (defaults to `TOKI_ROUTER`); without Kuzu the pure-Python resolver is used on its own |
| `TOKI_SHADOW_ALL` | `1` | log every prompt, not only disagreements |
| `TOKI_GENERATION` | `1` | re-enable the app's content generator (default: "write me a poem" makes an empty `poem.txt` and says why) |

## Priority: intents vs the Command Library
Unchanged from the app's long-standing order: its own intents first, the library only when they miss, and a library hit auto-runs only when it is
`safe` with at most one variable. The single new rule (`KgRouter._library_owns`): a file-acting intent chosen for a message that names no concrete
file and is, word for word, a library phrase ("Remove file share") defers to the library. `tests/test_toki_kg_wcl.py` pins both directions.
