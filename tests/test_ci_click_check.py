"""The pure parts of tools/ci_click_check.py (the Windows run itself happens in the click-check workflow)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import ci_click_check as cc  # noqa: E402


def test_pick_skips_dangerous_names_and_mixes_types():
    found = [("MenuItem", n) for n in ("File", "Edit", "View", "Help", "Exit", "Close Tab", "Print...", "file")]
    found += [("Button", "Delete"), ("Button", "Bold"), ("CheckBox", "Word wrap"), ("Button", ""), ("Button", "Sign in")]
    assert cc.pick(found, 4) == [("MenuItem", "File"), ("Button", "Bold"), ("CheckBox", "Word wrap"), ("MenuItem", "Edit")]
    names = [n for _, n in cc.pick(found, 50)]
    assert names == ["File", "Bold", "Word wrap", "Edit", "View", "Help"]


@pytest.mark.parametrize("answer, verdict", [
    ('Clicked "File" at (1, 2).', "changed"), ('I clicked "Copy", but nothing on screen seemed to change.', "nothing"),
    ("Couldn't confidently find \"x\"", "not clicked"),
])
def test_verdicts(answer, verdict):
    assert cc.verdict_of(answer) == verdict


@pytest.mark.parametrize("verdict, pixels, outcome", [
    ("changed", 5000, "agree: changed"), ("changed", 0, "not flagged"), ("changed", 80, "agree: changed"), ("nothing", 20, "agree: no change"),
    ("nothing", 5000, "false alarm"), ("not clicked", 5000, "not clicked"),
])
def test_judge(verdict, pixels, outcome):
    assert cc.judge(verdict, pixels) == outcome


def test_changed_pixels_ignores_what_already_flickered():
    Image = pytest.importorskip("PIL.Image")
    base = Image.new("RGB", (100, 100), "white")
    caret = base.copy()
    caret.paste((0, 0, 0), (10, 10, 12, 30))
    menu = caret.copy()
    menu.paste((0, 0, 0), (50, 50, 90, 90))
    assert cc.changed_pixels(base, base) == 0
    assert cc.changed_pixels(base, caret, noise=caret) == 0
    assert cc.changed_pixels(base, menu, noise=caret) == 1600
    assert cc.changed_pixels(base, Image.new("RGB", (50, 50))) == 10000
    assert cc.changed_box(base, menu) == (10, 10, 90, 90) and cc.changed_box(base, base) is None


def test_summary_counts():
    rows = [{"app": "a", "outcome": "false alarm", "seconds": 1.0}, {"app": "b", "outcome": "agree: changed", "seconds": 0.5}]
    md = cc.summary_markdown(rows)
    assert "| **all** | 1 | 0 | 1 | 0 | 0 |" in md and "slowest 1.00" in md
