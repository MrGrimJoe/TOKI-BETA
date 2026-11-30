"""
ci_click_check.py -- on a Windows runner, check TOKI's "nothing on screen seemed to change" verdict against pixels.

For each app in tools/ci_apps.json it clicks a sample of real controls through AppController.click(), and takes a
screenshot before and after (mouse parked away, so hover highlights don't count). Then:
  false alarm  TOKI said nothing changed, but the pixels did
  not flagged  TOKI reported a normal click, but the pixels are the same
Controls whose name suggests closing, deleting, installing, printing or signing out are never clicked.

This clicks things on whatever machine it runs on. It is meant for a throwaway CI runner.

usage:
  python tools/ci_click_check.py --out clickcheck [--only notepad,paint] [--per-app 14]
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from ci_capture_apps import _kill, expand, find_exe, load_manifest  # noqa: E402

SKIP_NAME = re.compile(
    r"close|exit|quit|delete|remove|uninstall|install|format|shut|restart|sign|log ?o|reset|clear|discard|print|"
    r"update|upgrade|buy|send|share|minimi[sz]e|maximi[sz]e|restore|feedback|default|sync|erase|empty|format|"
    r"turn off|power", re.I)
CHANGED_PIXELS = 40          # blinking carets are masked out first; one new digit in a calculator is about 80
PARKED = (2, 2)              # where the mouse rests while screenshots are taken


def pick(candidates, limit):
    """Up to `limit` safe controls, taking one of each control type in turn so menus don't crowd out the rest.
    candidates: (control_type, name) in tree order."""
    seen, by_type = set(), {}
    for ctrl_type, name in candidates:
        label = " ".join((name or "").split())
        if not label or len(label) > 50 or SKIP_NAME.search(label) or label.lower() in seen:
            continue
        seen.add(label.lower())
        by_type.setdefault(ctrl_type, []).append(label)
    chosen = []
    while len(chosen) < limit and any(by_type.values()):
        for ctrl_type in list(by_type):
            if by_type[ctrl_type] and len(chosen) < limit:
                chosen.append((ctrl_type, by_type[ctrl_type].pop(0)))
    return chosen


def changed_pixels(before, after, noise=None):
    """How many pixels differ between two PIL images, ignoring ones that already flicker between two `before`s."""
    from PIL import ImageChops

    def mask(a, b):
        return ImageChops.difference(a.convert("RGB"), b.convert("RGB")).convert("L").point(lambda v: 255 if v > 24 else 0)

    if before.size != after.size:
        return before.size[0] * before.size[1]
    diff = mask(before, after)
    if noise is not None and noise.size == before.size:
        diff = ImageChops.subtract(diff, mask(before, noise))
    return diff.histogram()[255]


def changed_box(before, after):
    """(left, top, right, bottom) around the differing pixels within the screenshot, or None."""
    from PIL import ImageChops
    if before.size != after.size:
        return None
    return ImageChops.difference(before.convert("RGB"), after.convert("RGB")).convert("L").point(
        lambda v: 255 if v > 24 else 0).getbbox()


def verdict_of(answer):
    if answer.startswith('Clicked "'):
        return "changed"
    if answer.startswith('I clicked "'):
        return "nothing"
    return "not clicked"


def judge(verdict, pixels):
    if verdict == "not clicked":
        return "not clicked"
    moved = pixels >= CHANGED_PIXELS
    if verdict == "nothing":
        return "false alarm" if moved else "agree: no change"
    return "agree: changed" if moved else "not flagged"


def summary_markdown(rows):
    outcomes = ["agree: changed", "agree: no change", "false alarm", "not flagged", "not clicked"]
    apps = sorted({r["app"] for r in rows})
    lines = ["## Click check against screenshots", "", "| app | " + " | ".join(outcomes) + " |",
             "|---|" + "---:|" * len(outcomes)]
    for app in apps + ["**all**"]:
        mine = [r for r in rows if app in ("**all**", r["app"])]
        lines.append(f"| {app} | " + " | ".join(str(sum(r["outcome"] == o for r in mine)) for o in outcomes) + " |")
    done = [r for r in rows if r["outcome"] != "not clicked"]
    for label, values in (("seconds per click", [r["seconds"] for r in done]),
                          ("of which not spent finding the control", [r["seconds"] - r.get("find", 0) for r in done])):
        if values:
            values.sort()
            lines += ["", f"{label}: median {values[len(values) // 2]:.2f}, slowest {values[-1]:.2f}"]
    return "\n".join(lines) + "\n"


# ── Windows only below ───────────────────────────────────────────────────

def _find_window(pattern, timeout):
    from pywinauto import Desktop
    rx = re.compile(pattern, re.IGNORECASE)
    end = time.time() + timeout
    while time.time() < end:
        for w in Desktop(backend="uia").windows():
            try:
                if rx.search(w.window_text() or "") and w.is_visible():
                    return w
            except Exception:
                continue
        time.sleep(1.0)
    return None


def _grab(window):
    """The window and the space around it, where menus and popups open; the taskbar clock is left out."""
    from PIL import ImageGrab
    screen = ImageGrab.grab()
    r = window.rectangle()
    box = (max(0, r.left - 200), max(0, r.top - 100), min(screen.width, r.right + 200),
           min(screen.height - 60, r.bottom + 200))
    return screen.crop(box) if box[2] > box[0] and box[3] > box[1] else screen


def check_app(app, out_dir, limit):
    """Appends one JSON line per click to <out>/<app>.jsonl, so a hang keeps what was already measured."""
    import app_control
    from pywinauto import mouse
    from pywinauto.keyboard import send_keys

    spent = {}
    find = app_control.resolve_target

    def timed_find(*args, **kwargs):
        started = time.time()
        try:
            return find(*args, **kwargs)
        finally:
            spent["find"] = spent.get("find", 0.0) + time.time() - started
    app_control.resolve_target = timed_find

    exe = find_exe(app)
    if not exe:
        print(f"{app['id']}: not installed", flush=True)
        return
    tmp = tempfile.mkdtemp(prefix="toki-click-")
    cmd = [exe] + [expand(a, tmp) for a in app.get("args", [])]

    def launch():
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        w = _find_window(app["title_regex"], 45)
        if w is not None:
            time.sleep(float(app.get("settle", 5)))
            try:
                w.set_focus()
            except Exception:
                pass
        return w

    try:
        win = launch()
        if win is None:
            print(f"{app['id']}: no window", flush=True)
            return
        found = []
        for e in win.descendants():
            try:
                kind = e.element_info.control_type
                r = e.rectangle()
                if kind in app_control._VERIFY_TYPES and e.is_visible() and e.is_enabled() and r.right > r.left:
                    found.append((kind, e.element_info.name or ""))
            except Exception:
                continue
        for kind, name in pick(found, limit):
            if _find_window(app["title_regex"], 2) is None:
                _kill(app)
                win = launch()
                if win is None:
                    break
            try:
                win = _find_window(app["title_regex"], 5) or win
                win.set_focus()
                mouse.move(coords=PARKED)
                time.sleep(0.8)
                noise = _grab(win)
                time.sleep(0.6)
                before = _grab(win)
                controller = app_control.AppController()
                spent.clear()
                started = time.time()
                answer = controller.click(name)
                if controller.pending_click:          # a tie: take the first, which is also a real click
                    spent.clear()
                    started = time.time()
                    answer = controller.answer_pending("1") or answer
                seconds = time.time() - started
                mouse.move(coords=PARKED)
                time.sleep(1.2)
                after = _grab(win)
                pixels = changed_pixels(before, after, noise)
                verdict = verdict_of(answer)
                row = {"app": app["id"], "type": kind, "name": name, "verdict": verdict, "pixels": pixels,
                       "seconds": round(seconds, 2), "find": round(spent.get("find", 0.0), 2),
                       "outcome": judge(verdict, pixels), "answer": answer[:200]}
                if row["outcome"] in ("false alarm", "not flagged"):
                    stem = re.sub(r"[^A-Za-z0-9]+", "_", f"{app['id']}_{name}")[:60]
                    row["where"] = changed_box(before, after)
                    before.save(os.path.join(out_dir, f"{stem}_before.png"))
                    after.save(os.path.join(out_dir, f"{stem}_after.png"))
                with open(os.path.join(out_dir, f"{app['id']}.jsonl"), "a", encoding="utf-8") as f:
                    f.write(json.dumps(row) + "\n")
                print(f"{app['id']:16} {kind:11} {name[:34]!r:38} {row['outcome']:17} pixels={pixels:<8} "
                      f"{seconds:.2f}s find={row['find']:.2f}s  {row.get('where') or ''}"
                      f"{'' if verdict != 'not clicked' else answer[:80]}", flush=True)
                send_keys("{ESC}{ESC}")
                time.sleep(0.5)
            except Exception as e:
                print(f"{app['id']}: {name!r}: {type(e).__name__}: {e}", flush=True)
    finally:
        _kill(app)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default=os.path.join(HERE, "ci_apps.json"))
    ap.add_argument("--out", default="clickcheck")
    ap.add_argument("--only", default="")
    ap.add_argument("--per-app", type=int, default=14)
    ap.add_argument("--per-app-timeout", type=float, default=300.0)
    ap.add_argument("--child", default="", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if sys.platform != "win32":
        sys.exit("ci_click_check.py needs Windows UI Automation.")
    apps = load_manifest(args.manifest)
    os.makedirs(args.out, exist_ok=True)
    if args.child:
        check_app(next(a for a in apps if a["id"] == args.child), args.out, args.per_app)
        return 0
    only = {x.strip() for x in args.only.split(",") if x.strip()}
    for app in apps:
        if (only and app["id"] not in only) or app.get("heavy"):
            continue
        child = [sys.executable, os.path.abspath(__file__), "--child", app["id"], "--out", args.out,
                 "--manifest", args.manifest, "--per-app", str(args.per_app)]
        try:
            subprocess.run(child, timeout=args.per_app_timeout)
        except subprocess.TimeoutExpired:
            print(f"{app['id']}: timed out", flush=True)
            _kill(app)
    rows = []
    for name in sorted(os.listdir(args.out)):
        if name.endswith(".jsonl"):
            with open(os.path.join(args.out, name), encoding="utf-8") as f:
                rows += [json.loads(line) for line in f if line.strip()]
    md = summary_markdown(rows)
    print(md)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(md)
    if not any(r["outcome"] != "not clicked" for r in rows):
        print("NOTHING was clicked -- failing so this isn't mistaken for a pass.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
