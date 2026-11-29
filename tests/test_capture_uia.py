"""Tests the pure parts of tools/capture_uia.py (redaction, dumping, matching a
clicked element back to the dump). The Windows/pywinauto parts are NOT covered."""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import capture_uia as cu


class _I:
    def __init__(s, n, t, c="", a=""): s.name, s.control_type, s.class_name, s.automation_id = n, t, c, a
class _R:
    def __init__(s, l, t, r, b): s.left, s.top, s.right, s.bottom = l, t, r, b
class _E:
    def __init__(s, n, t, rect=(0, 0, 50, 20), vis=True, en=True):
        s.element_info, s._r, s._v, s._e = _I(n, t), _R(*rect), vis, en
    def rectangle(s): return s._r
    def is_visible(s): return s._v
    def is_enabled(s): return s._e
class _W:
    def __init__(s, els, title="t"): s._els, s._t = els, title
    def descendants(s): return s._els
    def window_text(s): return s._t


def test_redaction():
    assert cu.redact("mail bob@example.com now") == "mail <email> now"
    assert cu.redact("see https://x.com/a?b=1") == "see <url>"
    assert cu.redact("order 1234567890") == "order <number>"
    assert cu.redact("Save as") == "Save as"


def test_dump_window_redacts_and_is_json_serialisable():
    w = _W([_E("Save", "Button"), _E("a@b.co", "Edit")], title="Inbox - me@x.org")
    d = cu.dump_window(w, "mail.exe")
    assert d["title"] == "Inbox - <email>" and d["elements"][1]["name"] == "<email>"
    json.dumps(d)
    raw = cu.dump_window(w, "mail.exe", do_redact=False)
    assert raw["elements"][1]["name"] == "a@b.co"


def test_dump_skips_unreadable_elements_and_respects_limit():
    class Bad(_E):
        def rectangle(s): raise RuntimeError("stale")
    d = cu.dump_window(_W([Bad("x", "Button"), _E("ok", "Button"), _E("ok2", "Button")]), "a.exe", limit=1)
    assert [e["name"] for e in d["elements"]] == ["ok"]


def test_element_index_prefers_the_one_under_the_click():
    win = cu.dump_window(_W([_E("Close", "Button", (900, 0, 940, 30)),
                             _E("Close", "TabItem", (250, 5, 266, 21))]), "chrome.exe")
    assert cu.element_index(win, {"name": "Close", "control_type": "TabItem"}, (258, 13)) == 1
    assert cu.element_index(win, {"name": "Close", "control_type": "Button"}, (920, 15)) == 0
    assert cu.element_index(win, {"name": "Nope", "control_type": "Button"}, (0, 0)) is None


def test_save_roundtrip(tmp_path):
    s = cu.new_session("snapshot")
    p = cu.save(s, str(tmp_path))
    assert json.load(open(p))["schema"] == cu.SCHEMA
