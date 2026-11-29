"""
ci_capture_apps.py -- on a Windows runner, launch each app in tools/ci_apps.json,
wait for its window, record the real UI Automation tree (tools/capture_uia.py's
dump format) plus a screenshot, then close the app.

Robustness design (this runs unattended and can't be debugged live):
  * every app runs in its OWN child process with a hard timeout, so a hang or crash
    in one app (COM, a huge Chromium tree) can't take the run down;
  * every outcome is a row in summary.json / the job summary -- nothing is silent;
  * a missing exe, no window, or a timeout is a 'skipped'/'failed' row, never a red
    build. The run only fails if NOT A SINGLE app was captured.

usage:
  python tools/ci_capture_apps.py --out captures [--only notepad,chrome] [--per-app-timeout 240]
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

_VAR = re.compile(r"%([^%]+)%")


def expand(s: str, tmp: str = "") -> str:
    """Expand %VAR% from the environment (case-insensitive) and {tmp}."""
    env = {k.lower(): v for k, v in os.environ.items()}
    s = _VAR.sub(lambda m: env.get(m.group(1).lower(), m.group(0)), s)
    return s.replace("{tmp}", tmp)


def load_manifest(path: str) -> List[Dict[str, Any]]:
    return json.load(open(path, encoding="utf-8"))["apps"]


def find_exe(app: Dict[str, Any], roots: Optional[List[str]] = None) -> Optional[str]:
    """First existing candidate; else a shallow (depth<=3) search of the program
    folders for app['exe']; else whatever is on PATH."""
    import shutil
    for c in app.get("candidates", []):
        p = expand(c)
        if os.path.isabs(p) and os.path.isfile(p):
            return p
        if not os.path.isabs(p):
            w = shutil.which(p)
            if w:
                return w
    exe = app.get("exe", "").lower()
    if roots is None:
        roots = [expand(r) for r in ("%ProgramFiles%", "%ProgramFiles(x86)%", "%LOCALAPPDATA%\\Programs")]
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        base_depth = root.rstrip(os.sep).count(os.sep)
        for dirpath, dirnames, filenames in os.walk(root):
            if dirpath.count(os.sep) - base_depth >= 3:
                dirnames[:] = []
            for f in filenames:
                if f.lower() == exe:
                    return os.path.join(dirpath, f)
    return shutil.which(app.get("exe", "")) if app.get("exe") else None


def count_clickable(elements: List[Dict[str, Any]]) -> int:
    import app_control
    return sum(1 for e in elements if e.get("control_type") in app_control._CLICKABLE_TYPES and e.get("name"))


def _kill(app: Dict[str, Any]) -> None:
    for img in app.get("kill_images", []):
        subprocess.run(["taskkill", "/F", "/T", "/IM", img], capture_output=True)


def _screenshot(path: str) -> bool:
    try:
        from PIL import ImageGrab
        ImageGrab.grab(all_screens=True).save(path)
        return True
    except Exception:
        return False


# ── child: one app ───────────────────────────────────────────────────────

def capture_one(app: Dict[str, Any], out_dir: str, timeout: float) -> Dict[str, Any]:
    import capture_uia
    from pywinauto import Desktop

    status: Dict[str, Any] = {"id": app["id"], "status": "failed", "note": ""}
    exe = find_exe(app)
    if not exe:
        status.update(status="skipped", note="exe not found (install failed or path differs -- edit tools/ci_apps.json)")
        return status
    status["exe"] = exe
    tmp = tempfile.mkdtemp(prefix="toki-ci-")
    cmd = [exe] + [expand(a, tmp) for a in app.get("args", [])]
    t0 = time.time()
    proc = None
    win = None
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        rx = re.compile(app["title_regex"], re.IGNORECASE)
        titles: List[str] = []
        deadline = time.time() + timeout
        while time.time() < deadline and win is None:
            titles = []
            for w in Desktop(backend="uia").windows():
                try:
                    t = w.window_text() or ""
                    if t:
                        titles.append(t)
                    if t and rx.search(t) and w.is_visible():
                        win = w
                        break
                except Exception:
                    continue
            if win is None:
                time.sleep(1.0)
        if win is None:
            status.update(status="no_window", note="no window matched title_regex",
                          titles_seen=sorted(set(titles))[:25])
            _screenshot(os.path.join(out_dir, f"{app['id']}.png"))
            return status

        time.sleep(float(app.get("settle", 5)))      # let accessibility trees populate
        t1 = time.time()
        d = capture_uia.dump_window(win, app["id"], do_redact=True)
        session = capture_uia.new_session("snapshot")
        session["app_id"] = app["id"]
        session["windows"].append(d)
        with open(os.path.join(out_dir, f"{app['id']}.json"), "w", encoding="utf-8") as f:
            json.dump(session, f, ensure_ascii=False, indent=1)
        shot = _screenshot(os.path.join(out_dir, f"{app['id']}.png"))
        status.update(status="captured", title=d["title"], elements=len(d["elements"]),
                      clickable=count_clickable(d["elements"]), dump_seconds=round(time.time() - t1, 1),
                      screenshot=shot, note=d.get("error", ""))
        if not d["elements"]:
            status.update(status="empty", note="window found but its UIA tree was empty")
        return status
    except Exception as e:
        status.update(status="failed", note=f"{type(e).__name__}: {e}")
        return status
    finally:
        status["seconds"] = round(time.time() - t0, 1)
        try:
            if not app.get("kill_images") and win is not None:
                win.close()                      # explorer-hosted windows: never kill explorer.exe itself
        except Exception:
            pass
        _kill(app)
        if proc is not None:
            try:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
            except Exception:
                pass


# ── parent: all apps ─────────────────────────────────────────────────────

def summary_markdown(rows: List[Dict[str, Any]]) -> str:
    lines = ["## Real-app capture", "", "| app | status | elements | clickable | seconds | note |", "|---|---|---:|---:|---:|---|"]
    for r in rows:
        note = (r.get("note") or "").replace("|", "/")[:110]
        lines.append(f"| {r['id']} | {r['status']} | {r.get('elements', '')} | {r.get('clickable', '')} | {r.get('seconds', '')} | {note} |")
    return "\n".join(lines) + "\n"


def run_all(args) -> int:
    apps = load_manifest(args.manifest)
    only = {x.strip() for x in args.only.split(",") if x.strip()}
    if only:
        apps = [a for a in apps if a["id"] in only]
    if not args.heavy:
        apps = [a for a in apps if not a.get("heavy")]
    os.makedirs(args.out, exist_ok=True)
    rows = []
    for app in apps:
        print(f"=== {app['id']}", flush=True)
        status_path = os.path.join(args.out, f"{app['id']}.status.json")
        if os.path.exists(status_path):
            os.remove(status_path)
        child = [sys.executable, os.path.abspath(__file__), "--child", app["id"], "--out", args.out,
                 "--manifest", args.manifest, "--window-timeout", str(args.window_timeout)]
        try:
            subprocess.run(child, timeout=args.per_app_timeout)
        except subprocess.TimeoutExpired:
            _kill(app)
            rows.append({"id": app["id"], "status": "timeout", "note": f"child exceeded {args.per_app_timeout}s (tree too big / hung)"})
            continue
        if os.path.exists(status_path):
            rows.append(json.load(open(status_path, encoding="utf-8")))
        else:
            rows.append({"id": app["id"], "status": "failed", "note": "child exited without a result"})
        print("   ->", rows[-1]["status"], rows[-1].get("note", ""), flush=True)
    with open(os.path.join(args.out, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(rows, f, indent=1)
    md = summary_markdown(rows)
    print(md)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(md)
    captured = sum(1 for r in rows if r["status"] == "captured")
    if captured == 0:
        print("NOTHING captured -- failing so this isn't mistaken for a pass.")
        return 1
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default=os.path.join(HERE, "ci_apps.json"))
    ap.add_argument("--out", default="captures")
    ap.add_argument("--only", default="")
    ap.add_argument("--heavy", action="store_true")
    ap.add_argument("--window-timeout", type=float, default=45.0, help="seconds to wait for the window to appear")
    ap.add_argument("--per-app-timeout", type=float, default=300.0, help="hard cap for one whole app")
    ap.add_argument("--child", default="", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if sys.platform != "win32":
        sys.exit("ci_capture_apps.py needs Windows UI Automation.")
    if args.child:
        app = next(a for a in load_manifest(args.manifest) if a["id"] == args.child)
        os.makedirs(args.out, exist_ok=True)
        st = capture_one(app, args.out, args.window_timeout)
        with open(os.path.join(args.out, f"{args.child}.status.json"), "w", encoding="utf-8") as f:
            json.dump(st, f)
        return 0
    return run_all(args)


if __name__ == "__main__":
    sys.exit(main())
