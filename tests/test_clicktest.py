"""tools/clicktest.py and tools/general_matcher.py: screen de-duplication, label
replay and the experimental fallback. The Windows mouse/UIA read is covered by
tests/e2e_windows, not here. Hand-made screens: nothing here says how well
matching works on real apps."""
import argparse
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import clicktest as ct
import general_matcher as gm


def _el(name, ctype="Button", x=0, y=0, automation_id=""):
    return {"name": name, "control_type": ctype, "class_name": "", "automation_id": automation_id,
            "rect": [x, y, x + 70, y + 30], "visible": True, "enabled": True}


def _window(*names, dx=0, app="demo.exe"):
    return {"app": app, "title": "w", "elements": [_el(n, x=dx + i * 80) for i, n in enumerate(names)]}


NAMES = ("Save", "Open", "Back", "Dismiss", "Find", "Print", "Help", "Undo", "Redo", "Zoom")


def _screens(tmp_path):
    return sorted(os.listdir(tmp_path / "screens"))


def test_same_screen_is_saved_once_even_after_the_window_moves(tmp_path):
    first = ct.store_screen(str(tmp_path), _window(*NAMES), 2)
    again = ct.store_screen(str(tmp_path), _window(*NAMES), 2)
    moved = ct.store_screen(str(tmp_path), _window(*NAMES, dx=300), 4)
    assert first[2] and not again[2] and not moved[2]
    assert (moved[0], moved[1]) == (first[0], 4) and len(_screens(tmp_path)) == 1


def test_different_screen_or_app_is_saved_separately(tmp_path):
    ct.store_screen(str(tmp_path), _window(*NAMES), 0)
    ct.store_screen(str(tmp_path), _window("One", "Two", "Three"), 0)
    ct.store_screen(str(tmp_path), _window(*NAMES, app="other.exe"), 0)
    assert len(_screens(tmp_path)) == 3


def test_pick_target_falls_back_to_the_clickable_element_under_the_mouse():
    w = {"app": "a", "elements": [_el("Toolbar", "ToolBar"), _el("Save"), _el("icon", "Image")]}
    assert ct.pick_target(w, {"name": "icon", "control_type": "Image"}, (10, 10)) == 1
    assert ct.pick_target(w, {"name": "x", "control_type": "Image"}, (999, 999)) is None


@pytest.mark.parametrize("said, expected", [
    ("the search thing", "Find"),
    ("close", "Dismiss"),
    ("go back", "Back"),
    ("preferences", "Settings"),
])
def test_general_matcher_knows_words_that_mean_the_same(said, expected):
    els = _window("Find", "Dismiss", "Back", "Settings", "Print")["elements"]
    assert els[gm.find(said, els)]["name"] == expected


def test_general_matcher_declines_when_unsure():
    els = _window("Find", "Search", "Print")["elements"]
    assert gm.find("the search thing", els) is None
    assert gm.find("the flux capacitor", els) is None
    assert gm.find("the button", els) is None


def test_general_matcher_uses_the_control_type_and_id():
    els = [_el("Search", "Button"), _el("Search", "Edit", x=100), _el("", "Button", x=200, automation_id="CloseButton")]
    assert gm.find("search box", els) == 1
    assert gm.find("close", els) == 2


def _args(tmp_path, wait=0):
    return argparse.Namespace(data=str(tmp_path), wait=wait, skip_app=[])


def test_add_then_run(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    window = _window("Save", "Dismiss", "Print")
    points = {"save": (10, 10), "close": (90, 10), "the flux capacitor": (170, 10)}
    said = list(points)
    phrases = iter(said + [""])
    queue = iter(said)

    def capture(skip):
        name = next(queue)
        i = said.index(name)
        e = window["elements"][i]
        return window, {"name": e["name"], "control_type": "Button"}, points[name]

    assert ct.cmd_add(_args(tmp_path), capture=capture, ask=lambda _: next(phrases)) == 0
    rows = [json.loads(x) for x in (tmp_path / "labels.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r["name"] for r in rows] == ["Save", "Dismiss", "Print"]
    assert len(_screens(tmp_path)) == 1
    assert ct.main(["run", "--data", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "current matcher: 1 correct, 0 wrong, 2 missed" in out
    assert "general fallback: 2 correct, 0 wrong, 1 missed" in out
    assert "phrases=3" in (tmp_path / "history.log").read_text(encoding="utf-8")


def test_run_reads_older_label_files_and_reports_bad_lines(tmp_path, capsys):
    session = {"schema": 1, "windows": [_window("Save", "Open", "Help")],
               "labels": [{"phrase": "save", "window": 0, "element": 0},
                          {"phrase": "lost", "window": 0, "element": None}]}
    (tmp_path / "20260101-000000-label.json").write_text(json.dumps(session), encoding="utf-8")
    (tmp_path / "labels.jsonl").write_text('not json\n{"said": "x", "screen": "gone", "element": 0}\n', encoding="utf-8")
    assert ct.main(["--data", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "line 1 skipped" in out and "(1, 1 app(s))" in out


def test_run_with_no_data_says_so(tmp_path, capsys):
    assert ct.main(["--data", str(tmp_path / "none")]) == 1
    assert "clicktest add" in capsys.readouterr().out
