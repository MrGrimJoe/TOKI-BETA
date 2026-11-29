"""Tests the pure parts of the real-apps CI tooling (manifest, path expansion/search,
install selection, the evaluation script's plumbing). The Windows-only parts
(launching apps, pywinauto) are exercised by the real-apps workflow itself, not here.

NOTE: the evaluation tests use tiny hand-made captures to check the script's
bookkeeping. They say nothing about how well matching works on real apps."""
import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import ci_capture_apps as cap
import ci_install_apps as inst
import eval_capture_robustness as ev

MANIFEST = os.path.join(os.path.dirname(__file__), "..", "tools", "ci_apps.json")


def _apps():
    return cap.load_manifest(MANIFEST)


def test_manifest_is_well_formed():
    apps = _apps()
    ids = [a["id"] for a in apps]
    assert len(ids) == len(set(ids)) and len(ids) >= 10
    for a in apps:
        assert a["group"] in ("builtin", "preinstalled", "choco"), a["id"]
        assert a["exe"] and a["candidates"] and a["title_regex"], a["id"]
        re.compile(a["title_regex"])
        assert isinstance(a["args"], list) and isinstance(a["kill_images"], list), a["id"]
        assert a["settle"] >= 1, a["id"]
        if a["group"] == "choco":
            assert a.get("choco"), a["id"]


def test_never_kills_the_shell():
    for a in _apps():
        assert "explorer.exe" not in [k.lower() for k in a["kill_images"]], a["id"]


def test_expand_env_and_tmp(monkeypatch):
    monkeypatch.setenv("TOKI_X", "C:\\Foo")
    assert cap.expand("%toki_x%\\bar") == "C:\\Foo\\bar"
    assert cap.expand("--dir={tmp}\\x", "T") == "--dir=T\\x"
    assert cap.expand("%NOT_SET_ANYWHERE%") == "%NOT_SET_ANYWHERE%"


def test_find_exe_candidate_then_search(tmp_path):
    exe = tmp_path / "Prog" / "sub" / "thing.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("x")
    app = {"exe": "thing.exe", "candidates": [str(tmp_path / "nope.exe")]}
    assert cap.find_exe(app, roots=[str(tmp_path)]) == str(exe)          # found by search
    app["candidates"] = [str(exe)]
    assert cap.find_exe(app, roots=[]) == str(exe)                        # found directly
    assert cap.find_exe({"exe": "zzz-missing.exe", "candidates": []}, roots=[str(tmp_path)]) is None


def test_install_selection():
    m = {"apps": [{"id": "a", "group": "builtin"},
                  {"id": "b", "group": "choco", "choco": "pb"},
                  {"id": "c", "group": "choco", "choco": "pc", "heavy": True}]}
    assert inst.packages(m, heavy=False, only=set()) == [("b", "pb")]
    assert inst.packages(m, heavy=True, only=set()) == [("b", "pb"), ("c", "pc")]
    assert inst.packages(m, heavy=True, only={"c"}) == [("c", "pc")]


def test_summary_markdown_rows():
    md = cap.summary_markdown([{"id": "x", "status": "captured", "elements": 5, "clickable": 3, "seconds": 1.2},
                               {"id": "y", "status": "skipped", "note": "a|b"}])
    assert "| x | captured | 5 | 3 | 1.2 |" in md and "a/b" in md


def _el(name, ctype="Button", x=0, w=70, vis=True, en=True):
    return {"name": name, "control_type": ctype, "class_name": "", "automation_id": "",
            "rect": [x, 10, x + w, 40], "visible": vis, "enabled": en}


def _capture(tmp_path, els, app="t"):
    (tmp_path / "t.json").write_text(json.dumps({"schema": 1, "windows": [{"app": app, "title": "w", "elements": els}]}))
    return str(tmp_path)


def test_eval_bookkeeping(tmp_path):
    els = [_el(n, x=i * 80) for i, n in enumerate(["File", "Edit", "View", "Save as", "Search Box"])]
    els.append(_el("Hidden thing", x=900, vis=False))
    els.append(_el("Zero area", x=950, w=0))
    els.append(_el("A label", ctype="Pane", x=1000))
    rep = ev.evaluate([_capture(tmp_path, els)])
    a = rep["apps"]["t"]
    assert a["targets"] == 5 and a["ambiguous_names"] == 0
    assert a["counts"]["exact"]["correct"] == 5          # bookkeeping check only


def test_eval_collisions_count_as_ambiguous_not_wrong(tmp_path):
    els = [_el("Close", x=0), _el("Close", x=100), _el("Open", x=200), _el("Save", x=300)]
    rep = ev.evaluate([_capture(tmp_path, els)])
    a = rep["apps"]["t"]
    assert a["ambiguous_names"] == 1
    assert a["counts"]["exact"].get("wrong", 0) == 0     # landing on either "Close" is not 'wrong'


def test_eval_variants_are_deterministic_and_sane():
    import random
    v1 = ev.variants("Address and search bar", random.Random("k"))
    v2 = ev.variants("Address and search bar", random.Random("k"))
    assert v1 == v2
    assert v1["filler"] == "the Address and search bar button"
    assert v1["partial"] == "Address and search"
    assert v1["typo"] != "Address and search bar"
    assert "partial" not in ev.variants("Save as", random.Random(1))


def test_eval_ignores_summary_and_status_files(tmp_path):
    (tmp_path / "summary.json").write_text("[]")
    (tmp_path / "x.status.json").write_text("{}")
    assert ev.evaluate([str(tmp_path)])["apps"] == {}


def test_eval_restores_app_control_patches(tmp_path):
    import app_control
    before = (app_control._get_focused_window, app_control._get_focused_window_title, app_control._ocr_find_text_on_screen)
    els = [_el(n, x=i * 80) for i, n in enumerate(["File", "Edit", "View", "Save"])]
    ev.evaluate([_capture(tmp_path, els)])
    assert before == (app_control._get_focused_window, app_control._get_focused_window_title, app_control._ocr_find_text_on_screen)


def test_parent_passes_arguments_the_child_accepts(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(cap.sys, "platform", "win32")
    monkeypatch.setattr(cap.subprocess, "run", lambda cmd, **kw: seen.append(cmd))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    cap.main(["--out", str(tmp_path), "--only", "notepad", "--window-timeout", "7"])
    got = []
    monkeypatch.setattr(cap, "capture_one", lambda app, out, timeout: got.append((app["id"], timeout)) or {})
    assert cap.main(seen[0][2:]) == 0
    assert got == [("notepad", 7.0)]
