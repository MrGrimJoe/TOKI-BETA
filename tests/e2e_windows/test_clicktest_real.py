"""Best-effort check of clicktest's Windows-only part on a real app: put the
mouse over a Notepad element, capture it, save it and replay it. Opt-in via
TOKI_REAL_APPS=1, like the other e2e test."""
import argparse
import os
import subprocess
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "tools"))

pytestmark = [
    pytest.mark.requires_windows,
    pytest.mark.skipif(sys.platform != "win32" or os.environ.get("TOKI_REAL_APPS") != "1",
                       reason="real-app e2e: set TOKI_REAL_APPS=1 on Windows"),
]


def test_hover_capture_and_replay_on_notepad(tmp_path, capsys):
    import capture_uia
    import clicktest
    from test_notepad_real import _wait_window
    proc = subprocess.Popen(["notepad.exe"])
    try:
        win = _wait_window("Notepad")
        assert win is not None, "Notepad window never appeared"
        time.sleep(3)
        win.set_focus()
        time.sleep(1)
        elements = capture_uia.dump_window(win, "notepad.exe")["elements"]
        named = [e for e in elements if e["name"] == "File" and e["control_type"] == "MenuItem"]
        assert named, [f"{e['control_type']}:{e['name']}" for e in elements]
        l, t, r, b = named[0]["rect"]
        import ctypes
        ctypes.windll.user32.SetCursorPos((l + r) // 2, (t + b) // 2)
        phrases = iter(["file", ""])
        args = argparse.Namespace(data=str(tmp_path), wait=1, skip_app=[])
        clicktest.cmd_add(args, ask=lambda _: next(phrases))
        assert clicktest.main(["run", "--data", str(tmp_path)]) == 0
        out = capsys.readouterr().out
        assert "-> MenuItem 'File'" in out and "current matcher: 1 correct" in out, out
    finally:
        subprocess.run(["taskkill", "/F", "/T", "/IM", "notepad.exe"], capture_output=True)
        proc.kill()
