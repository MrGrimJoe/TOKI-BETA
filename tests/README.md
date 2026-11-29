# tests/

The project's regression suite: **56 test files, 2,051 tests** (2,048 run by default; 3 are marked `disruptive` and excluded). It replaced "re-derive test cases by re-reading STATUS.md prose each session" long ago; STATUS.md still has the reasoning, the
tests are what actually keeps the behaviour from drifting.

## Run it

```bash
# toki_kg only: pure Python, no PyQt, no Kuzu, no network (~40 s)
pip install -r requirements-ci.txt
python -m pytest tests/test_toki_kg*.py -q --hypothesis-seed=0

# everything (what CI's "app suite" job does)
pip install -r requirements-ci.txt PyQt6 kuzu Pillow requests
QT_QPA_PLATFORM=offscreen python -m pytest tests -q -rfE --hypothesis-seed=0      # ~2.5 min on Linux
```

On Windows the same commands work without `QT_QPA_PLATFORM`; the `requires_windows` tests then run for real instead of being skipped.
`python run_all_tests.py --pytest-only` wraps the pytest run; without the flag it also drives the live-Ollama batch scripts (`batch_test_*.py`).

## What a run looks like on a Linux machine

`4 failed, 2034 passed, 68 skipped, 20 xfailed` (BETA 0.3.71, pytest 9, Python 3.12, PyQt6 offscreen, kuzu and yt-dlp installed). The 4 failures
are environmental: a LaTeX/pandoc PDF render and three tests that run real PowerShell. They are listed in `tests/ci_known_failures.txt`; CI fails
only on a failure that is **not** listed there, and when the run looks truncated (fewer than 1,900 tests, no summary line, no junit file;
`.github/scripts/check_failures.py`). CI also tells you when a listed test now passes. Remove a line when you fix the test; never add one to hide
a regression. The 68 skips are platform/browser conditions; the 20 xfails are documented, `strict=True` gaps (a fix turns the xfail into a hard
failure so the marker gets removed). Install `yt-dlp` (it is in `requirements.txt`) or the video-downloader tests fail on the missing module.

## Hygiene: the suite rewrites four tracked files, and puts them back

Running the whole suite modifies `toki_graph_db`, `conversation_memory.jsonl`, `execution_test_log.jsonl` and `vocab_staging.jsonl`. Earlier, a
second run on top of the mutated copies gave dozens of bogus errors. `tests/conftest.py` now snapshots those four files when the session starts
and restores them when it ends (session hooks, because tests skipped by a marker still append to `execution_test_log.jsonl`). Set
`TOKI_TEST_KEEP_DATA=1` to keep what a run wrote. Do not use the app while the tests run: what it writes in that window is rolled back too.

## What needs what

| Needs | Tests |
|---|---|
| nothing but pytest (+ hypothesis) | `test_toki_kg*.py` (except `test_toki_kg_app.py`), `test_extractor*.py`, `test_apis.py`, `test_file_*`, `test_conversion_engine.py`, ... |
| `kuzu` + the checked-in `toki_graph_db/` | `test_graph_router.py`, `test_wcl_resolver.py`, `test_wcl_*`, `test_tier_a_wcl_map.py`, ... (skipped or failing without it) |
| `PyQt6` (offscreen) + `kuzu` | everything that builds `WindowsAIAssistant()`: `test_orchestrator.py`, `test_toki_kg_app.py`, `test_component_router_health.py`, ... |
| a real Windows desktop / Chrome / pywinauto | the `requires_windows`, `requires_browser`, `requires_app_control` marks (see `pytest.ini`) |
| the CLINC150 + NL2Bash corpora | 2 tests in `test_toki_kg_properties.py`; `tools/fetch_corpora.sh <dir>` downloads both pinned to exact upstream commits and SHA-256 checked, then `TOKI_CORPORA=<dir>` (holds `clinc.json`, `nl.txt`). CI does this and fails if any toki_kg test skips; without them locally those 2 skip. |

## The toki_kg tests, and the checks that are not pytest

`test_toki_kg.py` (graph, engine, eval-set gates), `test_toki_kg_slots.py` (argument extraction, safety), `test_toki_kg_properties.py`
(hypothesis fuzzing), `test_toki_kg_round6.py` (the pre-wiring fixes, taught slang), `test_toki_kg_bridge.py` (router modes, fail-open),
`test_toki_kg_wcl.py` (the 1,160-command resolver and who wins between the app's intents and the library), `test_toki_kg_app.py` (the real
orchestrator with toki_kg active, poem.txt, router modes). Beyond pytest, `toki_kg/eval/` holds the generator, metamorphic, robustness,
self-check, mutation and CLINC/NL2Bash checks: see `toki_kg/README.md`.

## Every test file

| File | Tests | What it covers |
|---|---:|---|
| `execution/test_live_dispatch.py` | 65 | tests/execution/test_live_dispatch.py -- THE ONE OBJECTIVE: real, live execution of every registered intent (all 82, not just the 71 Tier A ones -- SE |
| `test_apis.py` | 33 | test_apis.py -- pins this session's (BETA 0.3.7) fix to apis.py's failure messages, plus the BETA 0.3.28 LocationCache failure-caching fix. Pure Pytho |
| `test_app_control.py` | 57 | test_app_control.py -- pins the LAUNCH_APP escaping fix from this session, PLUS (this pass) the actual click/type UI-Automation mechanism -- confirmed |
| `test_batch_test_live.py` | 8 | test_batch_test_live.py -- regression coverage for batch_test_live.py. |
| `test_cdp_now_playing.py` | 20 | test_cdp_now_playing.py -- unit tests for video_downloader/cdp_now_playing.py (BETA 0.3.44, new). Never opens a real socket: the HTTP discovery step a |
| `test_chain_split_viability.py` | 23 | test_chain_split_viability.py -- pins _split_chain_if_viable(), which rejects a chain split unless EVERY resulting segment independently looks like a  |
| `test_click_to_teach_flow.py` | 13 | test_click_to_teach_flow.py -- exercises the FULL click-to-teach round trip: teach() actually writing a real identity, AND a LATER resolve_target() ca |
| `test_clip_qr.py` | 33 | test_clip_qr.py -- thorough tests for clip_qr.py's three new capabilities: SAVE_CLIPBOARD_TO_FILE, GENERATE_QR_CODE, SCAN_QR_CODE. All new this sessio |
| `test_component_router_health.py` | 2 | test_component_router_health.py -- BETA 0.3.67, new. |
| `test_conversation_memory.py` | 20 | test_conversation_memory.py -- unit tests for the 10-turn rolling keyword memory (see conversation_memory.py's module docstring for the full design ra |
| `test_conversion_engine.py` | 32 |  |
| `test_desktop_mark_dragdrop.py` | 8 | test_desktop_mark_dragdrop.py -- exercises toki_desktop_mark.py's dragEnterEvent/dropEvent with REAL PyQt6 QDragEnterEvent/QDropEvent objects (constru |
| `test_display_strategy.py` | 43 | Tests for display_strategy.py. |
| `test_document_backend.py` | 13 | test_document_backend.py -- exercises document_backend.py against a REAL pandoc binary (installed in this sandbox via apt, not mocked/stubbed) to veri |
| `test_extractor.py` | 236 | test_extractor.py -- pins every slot-extraction case that's been manually verified (good or bad) across this project's own STATUS.md history, plus the |
| `test_extractor_clip_qr.py` | 16 | test_extractor_clip_qr.py -- slot extraction tests for the 3 new intents added this session: SAVE_CLIPBOARD_TO_FILE, GENERATE_QR_CODE, SCAN_QR_CODE. N |
| `test_file_convert_extraction.py` | 24 | test_file_convert_extraction.py -- BETA 0.3.66 (widget-context merge session). No dedicated test file existed for _extract_target_format()/_extract_co |
| `test_file_graph.py` | 42 | test_file_graph.py -- pins file_graph/ (BETA 0.3.44, checkpoint 4: the graph-based file organizer). |
| `test_file_grouping.py` | 11 | test_file_grouping.py -- pins file_grouping.py's GROUP_FILES_BY_EXTENSION (BETA 0.3.44, checkpoint 4's second half): "put all the pdfs and json files  |
| `test_file_index.py` | 17 | test_file_index.py -- pins extractor.FileIndex, added in BETA 0.3.6 to close a real gap in resolve_open_target(): step 2 of that cascade only ever che |
| `test_foreground_tracker.py` | 18 | test_foreground_tracker.py -- unit tests for the background poller that fixes app_control.py's _get_focused_window() grabbing TOKI's own window instea |
| `test_generator.py` | 12 | test_generator.py -- generator.py's name-extraction logic (extract_explicit_name()/infer_filename()), split apart in BETA 0.3.55 so orchestrator.py ca |
| `test_graph_router.py` | 112 | test_graph_router.py -- pins graph_router.classify()'s known-good hits and known-bad misclassifications from BETA 0.1-0.3.3's manual testing sessions. |
| `test_launch_app_run_alias.py` | 6 | test_launch_app_run_alias.py -- BETA 0.3.62: "run <app>" (e.g. "run vscode") previously didn't route to LAUNCH_APP at all -- neither ACTION_OPEN nor A |
| `test_macro_recorder.py` | 16 | test_macro_recorder.py -- storage helpers (list/load/save, all pure file I/O, no pynput needed) plus MacroPlayer's replay safety logic: verified direc |
| `test_media_browser.py` | 11 | tests/test_media_browser.py -- BETA 0.3.56. |
| `test_move_copy_context_e2e.py` | 3 | tests/test_move_copy_context_e2e.py |
| `test_open_cascade_integration.py` | 4 | test_open_cascade_integration.py -- proves the reported bug ("asked it to open apps last time it tried to open folder") is fixed end to end, by runnin |
| `test_open_target_cascade.py` | 13 | test_open_target_cascade.py -- pins the "app -> file/folder -> ask" cascade added to fix a real, reproduced bug: "open steam"/"open vscode"/ "open obs |
| `test_orchestrator.py` | 89 | test_orchestrator.py -- import-time and wiring sanity checks for orchestrator.py. Runs headless (no PyQt6/pywinauto/Ollama/Windows needed) -- same "di |
| `test_plugin_and_permissions.py` | 1 | test_plugin_and_permissions.py -- pins plugin loading only. |
| `test_ps_template_no_stray_double_braces.py` | 3 | tests/test_ps_template_no_stray_double_braces.py -- BETA 0.3.67 regression guard for a confidently-wrong bug found live-testing DISK_USAGE: its templa |
| `test_recent_folder_names_lru.py` | 3 | test_recent_folder_names_lru.py -- BETA 0.3.66 (widget-context merge session). Confirmed live: the "last 3 recently touched folder names" cache (used  |
| `test_recording_disambiguation.py` | 41 | test_recording_disambiguation.py -- BETA 0.3.49. |
| `test_resize_extraction.py` | 7 | test_resize_extraction.py -- covers a real bug found via chat review: RESIZE_SELECTED_FILE's percentage extraction ignored direction entirely, so "mak |
| `test_routing_generalization_sweep.py` | 140 | test_routing_generalization_sweep.py -- BETA 0.3.67, new. |
| `test_scheduling_and_conditionals.py` | 89 | test_scheduling_and_conditionals.py -- pins the SCHEDULE_COMMAND, CANCEL_SCHEDULED, and CONDITIONAL_COMMAND features (added to close the two real gaps |
| `test_selection_context.py` | 7 |  |
| `test_synonyms.py` | 40 | test_synonyms.py -- covers synonyms.py's SYNONYM_MAP/expand_synonyms/ is_matched_via_synonym in isolation, then confirms the whole thing actually clos |
| `test_target_memory.py` | 10 | test_target_memory.py -- click-to-teach persistent store, added the same session the feature was built. Uses a tmp_path fixture per test so nothing he |
| `test_tier_a_wcl_map.py` | 89 | test_tier_a_wcl_map.py -- verifies tier_a_wcl_map.py against the real Tier A intent templates and real WCL data (priority.md #11 groundwork), and exer |
| `test_toki_kg.py` | 116 | test_toki_kg.py -- tests for the knowledge-graph interpreter and personal overlay. |
| `test_toki_kg_app.py` | 7 | The app side of the toki_kg wiring: the poem.txt decision inside orchestrator._dispatch, and the router wrappers keeping the attributes the app reads  |
| `test_toki_kg_bridge.py` | 10 | bridge.py: modes, fail-open behaviour, shadow log. Author: MrMIB |
| `test_toki_kg_properties.py` | 25 | Property-based, metamorphic and benchmark tests for toki_kg -- none of them check a hand-picked answer. |
| `test_toki_kg_round6.py` | 36 | Round 6: the pre-wiring fixes (path traversal, dropped clauses, named-file override, mass move, content-edit delete), the poem.txt decision, taught sl |
| `test_toki_kg_slots.py` | 167 | Tests for toki_kg.slots / toki_kg.plan: argument filling, discourse, safety, and the failure modes catalogued from the ORIGINAL graph (time/date, non- |
| `test_toki_kg_wcl.py` | 34 | toki_kg.wcl (pure-Python Windows Command Library resolver) and the priority rules between the app's own intents and the library. Author: MrMIB |
| `test_tool_dispatcher_clip_qr.py` | 11 | test_tool_dispatcher_clip_qr.py -- confirms orchestrator.py's ToolDispatcher actually routes the 3 new intents to the right method on the right object |
| `test_value_masking.py` | 23 | test_value_masking.py -- formal tests for the v2.2 fix: masking likely slot-value regions (URLs, drive paths, quoted strings, bare filename tokens) be |
| `test_video_download_routing.py` | 37 | test_video_download_routing.py -- BETA 0.3.67, new. |
| `test_video_downloader.py` | 18 | test_video_downloader.py — unit tests for video_downloader/ (BETA 0.3.43, new). Never hits a real network or a real browser: now_playing's UI Automati |
| `test_voice_pipeline.py` | 12 | test_voice_pipeline.py -- pins the BETA 0.3.28 fix to the Ctrl+K "already capturing" race in HotkeyVoicePipeline._record_and_transcribe(). |
| `test_wcl_coverage_audit.py` | 23 | test_wcl_coverage_audit.py -- covers the fix from a full programmatic sweep of all 1,160 windows_command_library commands (PROJECT_STATE_OVERVIEW.md,  |
| `test_wcl_resolver.py` | 67 | test_wcl_resolver.py -- pins WCLResolver, a previously untested new subsystem found already wired into the project (wcl_resolver.py's DB_PATH points a |
| `test_wcl_slot_filling_integration.py` | 32 | test_wcl_slot_filling_integration.py -- proves the new single-variable WCL slot-filler (extractor.py's _extract_wcl_slots, wired in via orchestrator.p |

## Adding a new test when you find (or fix) a bug

Same pattern every time: name the test after the exact input that broke,
assert what the CORRECT output should be, and put a one-line comment
pointing back to how it was found (a live run, a specific message, etc.) --
same spirit as this project's own STATUS.md entries, just executable
instead of prose. If you're documenting a bug you haven't fixed yet, mark
it `@pytest.mark.xfail(reason="...", strict=True)` so it doesn't block the
suite but still tracks the gap.
