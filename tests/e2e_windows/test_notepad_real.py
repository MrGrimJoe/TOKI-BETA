"""
Best-effort END-TO-END check of TOKI's real click/type path against a real app.

Runs only when TOKI_REAL_APPS=1 on Windows (the real-apps workflow sets it) and is
skipped everywhere else, so it never affects normal runs. It is deliberately
small: it proves the real pywinauto/UI Automation chain (focused window ->
resolve_target -> mouse click -> send_keys) works at all on a real machine,
which no fake-tree test can. Breadth lives in tools/ci_capture_apps.py +
tools/eval_capture_robustness.py.

The workflow runs this with continue-on-error, so a failure here is a finding to
read, not a red build. Failure messages include the names actually found, so
the fix can be made from the log alone.
"""
import os
import re
import subprocess
import sys
import time

import pytest

pytestmark = [
    pytest.mark.requires_windows,
    pytest.mark.requires_app_control,
    pytest.mark.skipif(sys.platform != "win32" or os.environ.get("TOKI_REAL_APPS") != "1",
                       reason="real-app e2e: set TOKI_REAL_APPS=1 on Windows"),
]

TYPED = "toki real app test"


def _wait_window(title_regex: str, timeout: float = 30.0):
    from pywinauto import Desktop
    rx = re.compile(title_regex, re.IGNORECASE)
    end = time.time() + timeout
    while time.time() < end:
        for w in Desktop(backend="uia").windows():
            try:
                if rx.search(w.window_text() or "") and w.is_visible():
                    return w
            except Exception:
                continue
        time.sleep(0.5)
    return None


def _names(win, limit: int = 40):
    out = []
    for e in win.descendants():
        try:
            out.append(f"{e.element_info.control_type}:{e.element_info.name}")
        except Exception:
            continue
        if len(out) >= limit:
            break
    return out


def _read_text(win) -> str:
    for e in win.descendants():
        try:
            if e.element_info.control_type in ("Edit", "Document"):
                for getter in ("get_value", "window_text"):
                    try:
                        t = getattr(e, getter)()
                        if t:
                            return t
                    except Exception:
                        continue
        except Exception:
            continue
    return ""


def test_type_into_notepad_through_the_real_pywinauto_path():
    import app_control
    proc = subprocess.Popen(["notepad.exe"])
    try:
        win = _wait_window("Notepad")
        assert win is not None, "Notepad window never appeared"
        time.sleep(3)
        try:
            win.set_focus()
        except Exception:
            pass
        time.sleep(1)

        result = app_control.AppController().type_text("text editor", TYPED)
        time.sleep(1)
        text = _read_text(win)
        assert TYPED in text, (
            f"type_text said: {result!r}; text read back: {text!r}; "
            f"elements seen: {_names(win)}"
        )
    finally:
        subprocess.run(["taskkill", "/F", "/T", "/IM", "notepad.exe"], capture_output=True)
        proc.kill()


def test_opening_a_real_menu_is_seen_as_a_change():
    import app_control
    from pywinauto.keyboard import send_keys
    proc = subprocess.Popen(["notepad.exe"])
    try:
        win = _wait_window("Notepad")
        assert win is not None, "Notepad window never appeared"
        time.sleep(3)
        try:
            win.set_focus()
        except Exception:
            pass
        time.sleep(1)

        started = time.time()
        result = app_control.AppController().click("file menu")
        took = time.time() - started
        print(f"click said {result!r} after {took:.2f}s")
        send_keys("{ESC}")
        assert result.startswith('Clicked "'), f"click said: {result!r}; elements seen: {_names(win)}"
    finally:
        subprocess.run(["taskkill", "/F", "/T", "/IM", "notepad.exe"], capture_output=True)
        proc.kill()
