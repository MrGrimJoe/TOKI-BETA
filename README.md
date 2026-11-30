# TOKI BETA 0.3.71

A local-first desktop assistant for Windows. Type or speak a request, and TOKI maps it to a known command and runs it.

Created by **MrMIB**.

> **Beta, testing edition.** The automated tests run on GitHub Actions, but this version has not been tested live on a real Windows machine.

## Features

| Area | What you can ask for |
|---|---|
| Files and folders | Create, rename, move, copy, delete, read, open and find files; find duplicates; organize files by topic |
| Processes and system | Open or kill apps, take a screenshot, lock the PC, check battery, empty the Recycle Bin |
| Windows commands | A library of 1,160 commands for requests the built-in ones don't cover |
| Information | Weather, forecast, time, date, location, web search |
| App control | Click and type into on-screen elements, dictation, macro recording |
| File tools | Convert, resize, compress and extract files; make and scan QR codes |
| Video | Download a video from a link or from your browser |
| Timers | Timers and delayed commands |

Some examples:

```text
make a folder called Homework
kill chrome
what is tomorrow's date
weather in Karachi
resize photo.jpg to 800x600
set a timer for 10 minutes
take a screenshot and then empty the recycle bin
```

## Requirements

- Windows 10 or 11
- Python 3.12 recommended (CI also tests the router on 3.11)
- Google Chrome, for web search

Optional:

| Install | Needed for |
|---|---|
| [Ollama](https://ollama.com/) with `ollama pull phi4-mini` | Optional. Small talk only ("hi", "who are you"); everything else the routers can't resolve goes to web search |
| `pip install "qrcode[pil]" pyzbar` | Making and scanning QR codes |
| `ffmpeg` on PATH | Audio and video conversion, some video downloads |
| `pandoc` on PATH | Document conversion |
| `pip install pyyaml toml` | YAML and TOML conversion |
| `pip install websocket-client` | Better detection of the video playing in your browser |

## Install and run

```powershell
git clone https://github.com/MrGrimJoe/TOKI-v0.3.69-Testing-edition-.git
cd TOKI-v0.3.69-Testing-edition-
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python main.py
```

## Using TOKI

There is no chat window. TOKI is a small mark at the top centre of your screen.

| Action | Result |
|---|---|
| Double-click the mark | Type a request |
| Tap `Ctrl+K` | Speak; recording ends after a short silence |
| Hold `Ctrl+K` | Speak for as long as you hold it |
| Hover over the mark | See and cancel scheduled commands |
| Drop a file on the mark | Select it, then ask to convert, resize, compress or extract it |
| Click the mark while a confirmation is pending | Confirm the command |

Voice input is English only. Speech is transcribed on your machine; the speech models are downloaded on first use.

- `//command` runs a direct override.
- Quotes (`"..."` or `'...'`) mark a value to be taken literally.
- One message can hold up to four steps, joined with "and", "then" or ";".

## Safety

**Read this before using TOKI on files you care about.**

- **Built-in commands run immediately.** This includes delete (to the Recycle Bin), killing a process and emptying the Recycle Bin.
- **Clicking by name can still pick the wrong control.** When several controls match equally well, TOKI lists them and waits for a number. A target you taught it is confirmed (`yes`/`no`) before its first use. After a left click on a button, menu, tab, list item, checkbox or link, TOKI says so if nothing it can see changed; some actions, such as copying or saving, may change nothing visible.
- **Questions are not orders.** "How do I kill a process", "is the recycle bin empty" and similar questions about delete, kill, lock or emptying the Recycle Bin do nothing; say it as an order ("kill chrome") to run it. A polite request ("can you lock my pc?") counts as an order unless it has a condition or a "not" in it. "After 10 minutes", "10 minutes from now", "in half an hour" and "in 1h" schedule the command.
- **Orders with a condition are held back.** "Lock my pc when I'm idle" or "empty the bin unless ..." runs nothing and says why. To have TOKI wait, start with "if"; it can watch only for a low or full battery. The detection is word-based, so check unusual phrasings before relying on it.
- **Risky library commands ask first.** A `caution` or `destructive` command with up to two variables shows the exact command. Reply `yes` or click the mark to run it; any other message cancels it.
- **Complex library commands don't auto-run.** Commands with three or more variables are never run automatically.
- **File access is limited** to `D:\` and your Desktop for file operations. This limit does not apply to everything TOKI can do, such as launching apps or killing processes.
- **There is no Stop button** for a running command in the current interface.

## How it works

```text
your message
  -> scheduling and condition check
  -> built-in commands     toki_kg router, then the Kuzu graph router
  -> Windows library       only if no built-in command matched
  -> safety checks         ambiguity guard and confirmation
  -> argument extraction   asks a follow-up if something is missing
  -> run                   PowerShell, a Python tool, or UI Automation
```

Routing is local. When nothing matches, TOKI opens a web search. Ollama, if it is running on your machine, is only asked about small talk; with no model, small talk searches the web too.

### Network use

| Feature | Connects to |
|---|---|
| Weather and forecast | Open-Meteo (no API key) |
| Location | ipinfo.io |
| Web search | Opens a search page in Chrome |
| Video download | The video's site, through `yt-dlp` |
| First-time voice setup | Downloads the speech models |

## Configuration

| Variable | Values | Effect |
|---|---|---|
| `TOKI_ROUTER` | `kg` (default) | New `toki_kg` router first, old router as fallback |
| | `shadow` | Old router answers; disagreements are logged to `toki_shadow_log.jsonl` |
| | `legacy` | New router off |
| `TOKI_WCL` | same values | Overrides the mode for the Windows command library only |
| `TOKI_GENERATION` | `1` | Turns file content generation on (needs Ollama) |

With generation off, "write me a poem" creates an empty `poem.txt` and tells you so.

To see where the two routers disagreed:

```powershell
.venv\Scripts\python -m toki_kg.shadow_report
```

## Project layout

| Path | Contents |
|---|---|
| `main.py`, `main_widget.py` | Entry point and app wiring |
| `toki_desktop_mark.py` | The on-screen mark and its panels |
| `orchestrator.py` | Request pipeline and safety checks |
| `toki_kg/` | New router and command library resolver ([docs](toki_kg/README.md)) |
| `graph_router.py`, `wcl_resolver.py` | Older Kuzu-based routers, kept as fallback |
| `intents*.py`, `extractor.py` | Built-in commands and argument extraction |
| `apis.py`, `executor.py`, `app_control.py` | Tools, PowerShell runner, UI Automation |
| `voice_pipeline.py` | Voice input and dictation |
| `conversion_engine/`, `video_downloader/`, `file_graph/` | Conversion, downloads, file organizing |
| `plugins/` | Add your own commands ([guide](plugins/README.md)) |

## Tests

```powershell
.venv\Scripts\python -m pytest tests -q
```

Some tests need Windows, PowerShell or extra tools. See [tests/README.md](tests/README.md). The CI workflow is in `.github/workflows/tests.yml`.

## Known limitations

- Not yet tested live on Windows, or with real voice prompts.
- Some requests are routed to the wrong command. For example, "i had a rough day, talk with me" returns the date.
- General questions and unrecognised messages often open a web search.
- Follow-ups inside one message can be misread: "make a folder called Homework and then open it" asks what "open it" means.
- Scheduled commands are lost when TOKI closes.
- Conditional requests are unreliable. Some run the action at once, and others only ask a follow-up question.
- The new multi-step planner and taught slang are not connected to the app yet.
- Urdu support is a starter set.
- `install_autostart.py` starts only the on-screen mark, without the assistant behind it.

## More documentation

- [STATUS.md](STATUS.md): full change history
- [PROJECT_STATE_OVERVIEW.md](PROJECT_STATE_OVERVIEW.md): current state of the project
- [priority.md](priority.md): what's next

## License

[MrMIB License v1.0](LICENSE). In short: you may use TOKI if you credit MrMIB and link or mention this project. You may not modify or fork it, or sell it. See the license file for the full terms. It is not an open source license.
