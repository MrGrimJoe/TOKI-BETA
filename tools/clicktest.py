"""
clicktest.py -- test TOKI's click matching on the apps on YOUR machine.

    .\\clicktest add     say a phrase, hover over what you mean; repeat
    .\\clicktest         replay every saved phrase and print how matching did

Everything stays in uia_captures/ (ignored by git):
    labels.jsonl     one line per phrase -- the file that grows as you test
    screens/         each distinct screen a phrase points into, saved ONCE
    report.md        the latest full result
    history.log      one line per run, so you can see progress

Nothing is recorded unless you add a phrase, and a screen you have already
saved is reused. Screen files contain on-screen text (emails, URLs and long
numbers are redacted); read them before sharing.

The phrases are the useful data: they test how you actually talk. Matching is
replayed on the saved screen, so nothing gets clicked.
"""
import argparse
import datetime as _dt
import glob
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

import app_control as ac  # noqa: E402
import capture_uia as cu  # noqa: E402
import eval_capture_robustness as ev  # noqa: E402
import general_matcher as gm  # noqa: E402

SAME_SCREEN = 0.9  # share of (type, name) pairs two captures need to count as one screen


# ── screens and labels ───────────────────────────────────────────────────

def _on_screen(e):
    l, t, r, b = e["rect"]
    return r > l and b > t and r > -10000 and b > -10000


def _origin(window):
    shown = [e for e in window["elements"] if _on_screen(e)]
    return (min((e["rect"][0] for e in shown), default=0), min((e["rect"][1] for e in shown), default=0))


def _placed(window, e):
    """An element's rectangle relative to its window, so a moved window still matches."""
    x, y = _origin(window)
    l, t, r, b = e["rect"]
    return (e["control_type"], e["name"], l - x, t - y, r - x, b - y)


def _fingerprint(window):
    return {(e["control_type"], re.sub(r"\d+", "#", e["name"])) for e in window["elements"] if _on_screen(e)}


def store_screen(data_dir, window, index):
    """Save the screen unless an equivalent one exists.
    Returns (screen_id, index of the same element in the stored screen, is_new)."""
    folder = os.path.join(data_dir, "screens")
    os.makedirs(folder, exist_ok=True)
    app = re.sub(r"[^\w.-]", "_", window.get("app") or "app")
    wanted, mine = _placed(window, window["elements"][index]), _fingerprint(window)
    n = 1
    for path in sorted(glob.glob(os.path.join(folder, "*.json"))):
        with open(path, encoding="utf-8") as f:
            old = json.load(f)["windows"][0]
        if old.get("app") != window.get("app"):
            continue
        n += 1
        theirs = _fingerprint(old)
        if len(mine & theirs) / max(1, len(mine | theirs)) < SAME_SCREEN:
            continue
        for j, e in enumerate(old["elements"]):
            if _placed(old, e) == wanted:
                return os.path.basename(path)[:-5], j, False
    while os.path.exists(os.path.join(folder, f"{app}-{n}.json")):
        n += 1
    session = cu.new_session("screen")
    session["windows"].append(window)
    with open(os.path.join(folder, f"{app}-{n}.json"), "w", encoding="utf-8") as f:
        json.dump(session, f, ensure_ascii=False, indent=1)
    return f"{app}-{n}", index, True


def pick_target(window, identity, point):
    """The clickable element the mouse is on: the reported one if it is clickable,
    else the smallest clickable element under the point."""
    i = cu.element_index(window, identity, point)
    if i is not None and window["elements"][i]["control_type"] in ac._CLICKABLE_TYPES:
        return i
    x, y = point
    under = []
    for j, e in enumerate(window["elements"]):
        l, t, r, b = e["rect"]
        if e["control_type"] in ac._CLICKABLE_TYPES and _on_screen(e) and l <= x <= r and t <= y <= b:
            under.append(((r - l) * (b - t), j))
    return min(under)[1] if under else None


def load_labels(data_dir):
    """Yields (phrase, window, element index) from labels.jsonl and from any
    older `capture_uia.py label` files."""
    path = os.path.join(data_dir, "labels.jsonl")
    screens = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for number, line in enumerate(f, 1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                    sid = row["screen"]
                    if sid not in screens:
                        with open(os.path.join(data_dir, "screens", f"{sid}.json"), encoding="utf-8") as s:
                            screens[sid] = json.load(s)["windows"][0]
                    index = row["element"]
                    screens[sid]["elements"][index]  # fail here, not mid-run, on a bad hand edit
                    yield row["said"], screens[sid], index
                except (ValueError, KeyError, IndexError, TypeError, OSError) as e:
                    print(f"  labels.jsonl line {number} skipped: {type(e).__name__}: {e}")
    for old in sorted(glob.glob(os.path.join(data_dir, "*-label.json"))):
        with open(old, encoding="utf-8") as f:
            session = json.load(f)
        for lab in session.get("labels", []):
            if lab.get("element") is not None:
                yield lab["phrase"], session["windows"][lab["window"]], lab["element"]


# ── replay ───────────────────────────────────────────────────────────────

def current_match(phrase, window):
    """app_control.resolve_target() run against a saved screen: (match, reason)."""
    tree = [ev._Elem(d) for d in window["elements"]]
    saved = (ac._get_focused_window, ac._get_focused_window_title, ac._ocr_find_text_on_screen)
    ac._get_focused_window = lambda: ev._Win(tree)
    ac._get_focused_window_title = lambda: None
    ac._ocr_find_text_on_screen = lambda *a, **k: None
    try:
        return ac.resolve_target(phrase)
    finally:
        ac._get_focused_window, ac._get_focused_window_title, ac._ocr_find_text_on_screen = saved


def score_label(phrase, window, index):
    """((current outcome, what it picked), (outcome with the general fallback, pick))."""
    els = window["elements"]
    target = ev.center(els[index])
    match, reason = current_match(phrase, window)
    if isinstance(reason, ac.AskUser):  # TOKI would ask which one instead of clicking
        asked = ("asked", " / ".join(m[2] for m, _type in reason.options))
        return asked, asked
    if match is not None:
        result = ("correct" if (match[0], match[1]) == target else "wrong", match[2])
        return result, result
    j = gm.find(phrase, els)
    if j is None:
        return ("miss", None), ("miss", None)
    return ("miss", None), ("correct" if ev.center(els[j]) == target else "wrong", els[j]["name"])


def _commit():
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                              text=True, timeout=10).stdout.strip() or "?"
    except (OSError, subprocess.SubprocessError):
        return "?"


def _tally(c):
    asked = f", {c['asked'] + c['ask']} asked which one" if c["asked"] + c["ask"] else ""
    return f"{c['correct']} correct, {c['wrong']} wrong, {c['miss']} missed{asked}"


def cmd_run(args):
    now, general, problems, apps = Counter(), Counter(), [], set()
    for phrase, window, index in load_labels(args.data):
        a, b = score_label(phrase, window, index)
        now[a[0]] += 1
        general[b[0]] += 1
        apps.add(window.get("app", ""))
        if a[0] != "correct":
            meant = window["elements"][index]["name"] or "(unnamed)"
            problems.append(f"- {window.get('app', '?')}: said `{phrase}`, meant `{meant}`; "
                            f"current: {a[0]} {a[1] or ''}; with fallback: {b[0]} {b[1] or ''}")
    screens = os.path.join(args.data, "screens")
    synthetic = ev.evaluate([screens if os.path.isdir(screens) else args.data])
    auto = Counter()
    for c in synthetic["total"].values():
        auto.update(c)
    n = sum(now.values())
    if not n and not auto:
        print(f"Nothing to test in {args.data}. Add phrases first:  .\\clicktest add")
        return 1
    lines = [f"## clicktest ({_commit()})", ""]
    if n:
        lines += [f"**your phrases** ({n}, {len(apps)} app(s))",
                  f"- current matcher: {_tally(now)}",
                  f"- with experimental general fallback: {_tally(general)}", ""]
    else:
        lines += ["No phrases yet, so only generated descriptions were tested.", ""]
    if auto:
        lines += [f"**generated descriptions** ({sum(auto.values())}): {_tally(auto)}", ""]
    if problems:
        lines += ["### phrases the current matcher did not get right"] + problems
    report = "\n".join(lines) + "\n"
    print(report)
    os.makedirs(args.data, exist_ok=True)
    with open(os.path.join(args.data, "report.md"), "w", encoding="utf-8") as f:
        f.write(report)
    with open(os.path.join(args.data, "history.log"), "a", encoding="utf-8") as f:
        f.write(f"{_dt.datetime.now().isoformat(timespec='seconds')} {_commit()} phrases={n} apps={len(apps)} "
                f"current={now['correct']}/{now['wrong']}/{now['miss']}/{now['asked']} "
                f"general={general['correct']}/{general['wrong']}/{general['miss']}/{general['asked']} "
                f"generated={auto['correct']}/{auto['wrong']}/{auto['miss']}/{auto['ask']}  (correct/wrong/missed/asked)\n")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(report)
    return 0


# ── adding phrases (Windows) ─────────────────────────────────────────────

def capture_under_mouse(skip_apps):
    """(window dump, element identity, point) for whatever the mouse is over.
    Hovering instead of clicking means the screen cannot change before it is saved."""
    import ctypes
    from ctypes import wintypes
    from pywinauto import Desktop  # imported first: it makes the process DPI aware
    p = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(p))
    info = Desktop(backend="uia").from_point(p.x, p.y).element_info
    identity = {"name": cu.redact(getattr(info, "name", "") or ""),
                "control_type": getattr(info, "control_type", "") or ""}
    win, app = cu._window_of(info, skip_apps)
    if win is None:
        return None
    return cu.dump_window(win, app), identity, (p.x, p.y)


def cmd_add(args, capture=capture_under_mouse, ask=input, pause=time.sleep):
    os.makedirs(args.data, exist_ok=True)
    skip = {a.lower() for a in args.skip_app}
    print("Type what you would SAY to click something (blank to finish).")
    print(f"Then hover the mouse over it -- don't click -- and wait {args.wait} seconds.\n")
    added = 0
    while True:
        try:
            phrase = ask("Say> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not phrase:
            break
        for left in range(args.wait, 0, -1):
            print(f"   {left}...", end="", flush=True)
            pause(1)
        print()
        try:
            got = capture(skip)
        except Exception as e:
            print(f"   couldn't read the screen: {type(e).__name__}: {e}")
            continue
        index = pick_target(*got) if got else None
        if index is None:
            print("   nothing clickable found there (or that app is skipped); not saved.")
            continue
        window = got[0]
        sid, stored, new = store_screen(args.data, window, index)
        name = window["elements"][index]["name"] or "(unnamed)"
        row = {"said": cu.redact(phrase), "app": window.get("app", ""), "screen": sid, "element": stored,
               "name": window["elements"][index]["name"], "control_type": window["elements"][index]["control_type"]}
        with open(os.path.join(args.data, "labels.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        added += 1
        print(f"   saved: {phrase!r} -> {row['control_type']} {name!r} "
              f"({'new screen' if new else 'known screen'} {sid})")
    print(f"{added} phrase(s) added. Test them with:  .\\clicktest")
    return 0


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # app names can hold characters the console can't show
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", nargs="?", default="run", choices=["run", "add"])
    ap.add_argument("--data", default=os.path.join(ROOT, "uia_captures"))
    ap.add_argument("--wait", type=int, default=4, help="seconds to move the mouse after typing a phrase")
    ap.add_argument("--skip-app", action="append", default=[], help="process name never to record")
    args = ap.parse_args(argv)
    if args.command == "add":
        if sys.platform != "win32":
            sys.exit("Adding phrases reads Windows UI Automation and only runs on Windows.")
        try:
            import pywinauto  # noqa: F401
        except ImportError:
            sys.exit("pywinauto is missing for this Python. Set the project up once:  .\\run.ps1 -PytestOnly")
        return cmd_add(args)
    return cmd_run(args)


if __name__ == "__main__":
    sys.exit(main())
