# Status of the original graph's failure list

Legend: **FIXED** (fixed + a test that fails without it) · **PARTIAL** (improved, gap stated) · **NOT DONE** · **OUT OF SCOPE** (not in `toki_kg`).
"Tuned on" means the example was used to find the fix, so it is no longer an independent measurement.
Numbers are from a Linux sandbox. `tests/test_toki_kg_slots.py` holds the regression tests named below.

## Accuracy bugs in the new graph
| Item | Status | Evidence |
|---|---|---|
| Time questions regressed on CLINC (3/30 vs 28/30 old router) | **FIXED** | CLINC time 27/30 (+1 asked). *Tuned on.* `test_time_and_date_questions` |
| "what time is it in dallas" / "whats the exact time" only ask; "what day are we in" / "please tell me what today is" miss | **FIXED** | now dispatch; a *place* is refused with a clear question instead of answering the local time (`test_time_in_another_city_…`) |
| Date questions 12/30 vs 17/30; "tomorrow's date" confused with forecast | **FIXED** | CLINC date 23/30 (+5 asked); `tomorrows date` -> GET_DATE with `day_offset`. handler supports `day_offset` (`apis.py`, `intents.py`, `extractor.py`) |
| Statement rule blocks "the time is what" / "today is what day of the week" | **FIXED** | wh-word inside a statement makes it a question |
| Modifiers / place names drag confidence down | **PARTIAL** | place and offset words are absorbed for time/date/weather; other free-form modifiers can still lower confidence |
| ~1.3% of non-commands fire an action (to-do list, yen, "your new name is joe", "are you a person…", "off days") | **FIXED** (named cases) | all five refused (`test_non_commands_do_not_dispatch`). CLINC: 72 of 5,320 (1.35%) would still run; 39 of the 87 intent-level matches are legitimate web searches |
| "write me a poem about love" triggers file generation | **PARTIAL** | asks (`STRICT_GENERATE_FILE=True`); still your decision |
| Destructive intents on non-destructive commands 0.20% vs 0.08% | **FIXED** | CLINC destructive that would actually run: **0 of 5,320**; 4 intent-level matches become questions. "Exits from process…" no longer dispatches |
| NL2Bash 7% inconsistent (disk usage -> FIND_FILES, "prints full path" -> RESOLVE_PATH) | **FIXED** (on my rules) | 11 of 5,213 dispatches violate my 5 rules; descriptive verbs refused. *Disk-usage rule tuned on.* Only 5 rules were checked |
| "organize by file type into folders" picks the wrong command | **NOT DONE** | dev set still 1 WRONG; arguably the label is wrong |
| "how many items" can't tell files from folders | **NOT DONE** | |
| Typos keep result 42% vs 63% | **FIXED** | 72.1% on your phrasing corpus (wrong *different* command 0.49%). Different corpus/method than yours, so not strictly comparable |
| `hey toki,` prefix keeps 66% vs 91% | **FIXED** | 100% |
| Non-English / mixed input | **PARTIAL** | Roman-Urdu + Urdu-script *starter pack*: "lock kro mera pc" and "کمپیوٹر لاک کرو" work; most real Urdu will still ask/miss |
| Only 74 Tier-A commands, not 1,160 WCL | **NOT DONE** | |
| Hand-written vocabulary, new phrasings can miss | **PARTIAL** | typo tolerance + generator with held-out vocabulary (≥ 95% enforced); frames-only on your corpus is 72.8%. Still hand-written |

## Personal learning
| Item | Status | Evidence |
|---|---|---|
| Can't learn new slang (3/5 missed after 8 confirmations) | **NOT DONE** | `user.py` learning logic untouched |
| Measured benefit tiny (+1/139) | **NOT DONE** | not re-measured |
| Negative learning can make things worse | **NOT DONE** | |
| Slows ~2.5x with a learned model | **FIXED** | 0.38 ms median / 0.45 ms p99 vs 0.22 ms without (1.7x); decay-aware cache |
| Evidence table grows without limit | **FIXED** | hard-capped: 4,000 evidence rows / 2,000 episodes after 3,000 learn calls (was 8,971 and growing) |

## Integration and robustness
| Item | Status | Evidence |
|---|---|---|
| User-model DB errors from another thread | **FIXED** | one lock + `check_same_thread=False`; 8-thread test |
| Corrupt DB file crashes startup | **FIXED** | quarantined as `*.corrupt-<ts>`, starts clean |
| No input length cap (40 KB took 1.2 s) | **FIXED** | > 600 chars -> instant `miss` (< 1 ms) |
| Instance attribute shared between calls (latent race) | **FIXED** | `_name_values` removed; per-call state lives in the trace; concurrent test |
| Not run inside the orchestrator / on Windows | **NOT DONE** | |
| Wiring contract is an assumption; `orchestrator.py` never read | **NOT DONE** | I did not read it either. The handler contract is in README |
| `toki_user.db` needs `.gitignore` | **FIXED** | added with `*.corrupt-*`; tested |
| `test_voice_pipeline` needs PyQt6 | **OUT OF SCOPE** | runs with PyQt6 offscreen installed (the full suite has the same failing set with and without these changes; see `tests/README.md`) |

## Variable extraction (existing `extractor.py`)
`extractor.py` itself is **unchanged**. These are fixed *in `slots.py`*, so they only help once the orchestrator uses `slots.py`.
| Item | Status | Evidence |
|---|---|---|
| Shell characters stay in names (`a; rm -rf /`, `test\|calc.exe`) | **FIXED** in slots | name refused, never truncated (`test_hostile_names_…`) |
| "delete notes.txt and report.docx" is one path | **FIXED** in slots | planner makes one step per target |
| "move notes.txt to my desktop" makes a folder "my desktop" | **FIXED** in slots | `Desktop` |
| "kill all processes" -> process "all processes" | **FIXED** in slots | asks for a target; mass actions never ready |
| App names accept whole commands (`cmd /c del C:\*`, `powershell -enc …`) | **FIXED** in slots | refused; plain `open cmd` still works. Handler's shell use **not tested** |
| Clipboard value includes "to my clipboard" | **FIXED** in slots | |
| Reserved Windows name `con`; "kill explorer.exe" allowed | **FIXED** in slots | `con/nul/aux/com1…` refused; protected processes need confirmation |
| Router and extractor parse separately and can disagree | **FIXED by design** | one parse feeds both; still needs wiring |
| Tested on Linux, Windows path behaviour unverified | **NOT DONE** | |

## Problems with the testing itself
| Item | Status | Note |
|---|---|---|
| Held-out/blind sets were not blind | **PARTIAL** | new independent sources added (generator, CLINC, NL2Bash, metamorphic, fuzz). **But I then tuned on several of them** — see README CAVEATS |
| Dev set tuned by the old router | not changed | |
| README "0 wrong dispatches" holds only on own sets | **FIXED** | README now states which numbers are tuned-on |
| Results table lacks independent findings | **FIXED** | README + TESTING_LOG |
| CLINC labels from other domains (some "false dispatches" are legitimate) | **PARTIAL** | I eyeballed them (SEARCH_WEB is legitimate); new "would actually run" metric |
| CLINC "time in other city" debatable | handled | place -> question, counted as correct intent |
| NL2Bash is Unix-technical | stated | 12,607 descriptions used; only 5 consistency rules; no labels |
| Learning simulation idealised | **NOT DONE** | |

## Not tested at all yet
| Item | Status |
|---|---|
| Real prompts from you, incl. voice-transcribed | **NOT DONE** — only *simulated* noise (um/uh/stutter/fillers) |
| Several requests in one message | **PARTIAL** — planner handles `and`/`then`/`;` chains and "open chrome and search cats"; no real-world data |
| Time-expression handling that runs before the router | **NOT DONE** |
| Memory use / long-running behaviour | **NOT DONE** (bounded DB and thread tests only) |
| Handlers' execution side, incl. shell use | **NOT DONE** |

## Round 6 additions
| Item | Status | Evidence |
|---|---|---|
| Path traversal (`../`, UNC) refused again | FIXED | `tests/test_toki_kg_round6.py::test_parent_traversal_is_refused` |
| System location / whole drive as create or move target | FIXED (confirm) | `test_system_location_create_needs_ok` |
| A mentioned target silently dropped | FIXED (plan asks) | `test_a_named_target_is_never_silently_dropped` |
| A verb-led clause silently dropped (`open notepad and kill it`) | FIXED | `test_a_verb_led_tail_is_its_own_step` |
| Named file ignored for resize/convert/compress | FIXED in slots AND in the app path (`explicit_source` in `extractor.py`/`apis.py`) | `test_a_named_file_overrides_the_selection` |
| `move all ...` ready with no confirmation | FIXED | `test_mass_move_is_not_ready` |
| `delete line 2 in x.txt` deletes the file | FIXED | `test_deleting_content_is_never_read_as_deleting_the_file` |
| `organize by file type` with no folder | FIXED (confirm) | `test_bulk_organize_without_a_folder_needs_ok` |
| `how many items` ambiguity | FIXED (counts both) | `test_how_many_items_counts_files_and_folders` |
| Learning new slang | DONE (explicit teaching; not automatic) | `test_taught_*`, `test_lessons_survive_in_the_user_model` |
| Poem/story decision | DECIDED and wired: empty named file + notice in `plan.py` and in `orchestrator._dispatch` (`TOKI_GENERATION=1` restores the generator) | `test_creative_write_makes_an_empty_named_file_...` |
| `GET_DATE` day_offset | FIXED in `apis.py`/`intents.py`/`extractor.py` | `extractor.extract_slots("GET_DATE", "tomorrow's date")` |
| `interpret` slowdown | PARTLY recovered (0.38 -> 0.28 ms) | frame scoring skipped for unrelated commands |
| Wiring | DONE, active by default (`TOKI_ROUTER=kg`; `shadow` / `legacy` available) | `tests/test_toki_kg_bridge.py` |
| `hypothesis` in requirements | FIXED | `requirements.txt` |
| 1,160 WCL commands | DONE (pure-Python resolver, wired and used first; Kuzu, when present, is the fallback) | `tests/test_toki_kg_wcl.py`: all 2,133 library examples resolve to their own command |
| Real / voice prompts | NOT DONE (shadow log collects real ones) | |
| Urdu | Starter pack only; not a priority | |

