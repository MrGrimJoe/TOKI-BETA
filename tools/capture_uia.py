"""
capture_uia.py -- records REAL UI Automation trees from your Windows machine so
TOKI's click targeting can be trained and tested on real apps instead of
hand-written fakes.

Run on Windows, inside TOKI's venv (pywinauto is already in requirements.txt):

    .venv\\Scripts\\python tools\\capture_uia.py snapshot
    .venv\\Scripts\\python tools\\capture_uia.py label

snapshot  Dumps every visible top-level window (name, control type, class,
          automation id, rectangle, visible, enabled) for each element.
label     Repeats: you type what you WOULD SAY ("the search box"), then click
          the element you mean. Saves phrase -> element plus that window's
          tree. This is the training signal; snapshot alone has no answers.

Output goes to ./uia_captures/<timestamp>-<mode>.json. Open it and read it
before sharing -- it contains on-screen text. Use --skip-app to leave apps out
(e.g. --skip-app outlook.exe --skip-app whatsapp.exe). Emails, URLs and long
digit runs are redacted by default; --no-redact turns that off.

NOT TESTED ON WINDOWS yet: the pure parts (redaction, serialising, schema) are
unit-tested; the pywinauto calls were written from its documented API.
"""
import argparse
import datetime as _dt
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional

SCHEMA = 1
MAX_ELEMENTS_PER_WINDOW = 4000

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_LONG_DIGITS = re.compile(r"\d{6,}")


def redact(text: str) -> str:
    if not text:
        return text or ""
    text = _EMAIL.sub("<email>", text)
    text = _URL.sub("<url>", text)
    return _LONG_DIGITS.sub("<number>", text)


def dump_element(elem, do_redact: bool = True) -> Optional[Dict[str, Any]]:
    """One element -> plain dict, or None if its properties can't be read."""
    try:
        info = elem.element_info
        r = elem.rectangle()
        name = getattr(info, "name", "") or ""
        return {
            "name": redact(name) if do_redact else name,
            "control_type": getattr(info, "control_type", "") or "",
            "class_name": getattr(info, "class_name", "") or "",
            "automation_id": getattr(info, "automation_id", "") or "",
            "rect": [r.left, r.top, r.right, r.bottom],
            "visible": bool(elem.is_visible()),
            "enabled": bool(elem.is_enabled()),
        }
    except Exception:
        return None


def dump_window(win, app: str, do_redact: bool = True, limit: int = MAX_ELEMENTS_PER_WINDOW) -> Dict[str, Any]:
    try:
        title = win.window_text() or ""
    except Exception:
        title = ""
    elements: List[Dict[str, Any]] = []
    try:
        for elem in win.descendants():
            d = dump_element(elem, do_redact)
            if d is not None:
                elements.append(d)
            if len(elements) >= limit:
                break
    except Exception as e:  # keep whatever was read; note the failure
        return {"app": app, "title": redact(title) if do_redact else title,
                "elements": elements, "error": f"{type(e).__name__}: {e}"}
    return {"app": app, "title": redact(title) if do_redact else title, "elements": elements}


def element_index(window: Dict[str, Any], identity: Dict[str, str], point) -> Optional[int]:
    """Index of the element in a dumped window that best matches a clicked
    element: same name + control type, and (if several) the one whose
    rectangle contains the click point, smallest area first."""
    hits = [i for i, e in enumerate(window["elements"])
            if e["name"] == identity.get("name") and e["control_type"] == identity.get("control_type")]
    if not hits:
        return None
    x, y = point

    def area(i):
        l, t, r, b = window["elements"][i]["rect"]
        return (r - l) * (b - t)

    inside = [i for i in hits
              if window["elements"][i]["rect"][0] <= x <= window["elements"][i]["rect"][2]
              and window["elements"][i]["rect"][1] <= y <= window["elements"][i]["rect"][3]]
    return min(inside or hits, key=area)


def new_session(mode: str) -> Dict[str, Any]:
    return {"schema": SCHEMA, "mode": mode,
            "captured_at": _dt.datetime.now().isoformat(timespec="seconds"),
            "windows": [], "labels": []}


def save(session: Dict[str, Any], out_dir: str) -> str:
    os.makedirs(out_dir, exist_ok=True)
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(out_dir, f"{stamp}-{session['mode']}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(session, f, ensure_ascii=False, indent=1)
    return path


# ── Windows-only parts ───────────────────────────────────────────────────

def _process_name(pid: int) -> str:
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buf))
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return os.path.basename(buf.value).lower()
        finally:
            k32.CloseHandle(h)
    except Exception:
        pass
    return ""


def _top_level_windows(skip_apps):
    from pywinauto import Desktop
    out = []
    for w in Desktop(backend="uia").windows():
        try:
            if not w.is_visible() or not (w.window_text() or "").strip():
                continue
            app = _process_name(w.process_id())
            if app in skip_apps:
                continue
            out.append((w, app))
        except Exception:
            continue
    return out


def cmd_snapshot(args) -> None:
    session = new_session("snapshot")
    for w, app in _top_level_windows(set(args.skip_app)):
        d = dump_window(w, app, not args.no_redact)
        print(f"  {app or '?':24} {len(d['elements']):5} elements  {d['title'][:50]}")
        session["windows"].append(d)
    print("Saved:", save(session, args.out))


def _window_of(elem_info, skip_apps):
    """Walk up from a clicked element to its top-level window."""
    from pywinauto import Desktop
    cur = elem_info
    for _ in range(60):
        parent = getattr(cur, "parent", None)
        if parent is None or getattr(parent, "class_name", "") == "#32769":
            break
        cur = parent
    for w, app in _top_level_windows(skip_apps):
        if getattr(w.element_info, "handle", None) == getattr(cur, "handle", object()):
            return w, app
    return None, ""


def cmd_label(args) -> None:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import app_control as ac
    from pywinauto import Desktop
    skip = set(args.skip_app)
    session = new_session("label")
    seen: Dict[str, int] = {}
    print("Type what you would SAY to click something (blank to finish).")
    print("Then, within 15 seconds, click that element in the other app.\n")
    while True:
        phrase = input("Say> ").strip()
        if not phrase:
            break
        print("   click it now...")
        pt = ac.wait_for_single_click(15.0)
        if pt is None:
            print("   no click seen, skipped.")
            continue
        info = Desktop(backend="uia").from_point(*pt).element_info
        identity = {"name": getattr(info, "name", "") or "",
                    "control_type": getattr(info, "control_type", "") or "",
                    "class_name": getattr(info, "class_name", "") or ""}
        win, app = _window_of(info, skip)
        if win is None:
            print("   couldn't find that window (or its app is skipped), skipped.")
            continue
        key = f"{app}|{win.window_text()}"
        if key not in seen:
            seen[key] = len(session["windows"])
            session["windows"].append(dump_window(win, app, not args.no_redact))
        wi = seen[key]
        idx = element_index(session["windows"][wi], {k: (redact(v) if not args.no_redact and k == "name" else v)
                                                      for k, v in identity.items()}, pt)
        session["labels"].append({"phrase": phrase, "point": list(pt), "window": wi, "element": idx,
                                  "clicked": {**identity, "name": redact(identity["name"]) if not args.no_redact else identity["name"]}})
        print(f"   saved: {phrase!r} -> {identity['control_type']} {identity['name']!r} in {app}")
    print("Saved:", save(session, args.out))


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["snapshot", "label"])
    ap.add_argument("--out", default="uia_captures")
    ap.add_argument("--skip-app", action="append", default=[], help="process name to leave out, e.g. outlook.exe")
    ap.add_argument("--no-redact", action="store_true")
    args = ap.parse_args(argv)
    args.skip_app = [a.lower() for a in args.skip_app]
    if sys.platform != "win32":
        sys.exit("This tool reads Windows UI Automation and only runs on Windows.")
    (cmd_snapshot if args.mode == "snapshot" else cmd_label)(args)


if __name__ == "__main__":
    main()
