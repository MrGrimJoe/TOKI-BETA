"""
test_heavy_testing_findings.py -- regression tests for the problems found by a heavy adversarial pass over
BETA 0.3.70 (live orchestrator path, RunningCommand mocked so the exact PowerShell text can be inspected).

Everything marked xfail(strict=True) is a CONFIRMED bug: a fix turns it into a hard failure so the marker gets
removed. Everything else is a guard that passes today.

Author: MrMIB
"""
import threading
from unittest.mock import patch

import pytest

import executor
import orchestrator

CURLY = ["\u2019", "\u2018", "\u201a", "\u201b"]   # PowerShell treats all four as a single quote


# ---------------------------------------------------------------- pure escaping
@pytest.mark.parametrize("q", CURLY)
def test_escape_neutralises_curly_single_quotes(q):
    out = orchestrator._escape_ps_slot(f"x{q}; calc #")
    assert q * 2 in out


def test_escape_ascii_quote_still_doubled():
    assert orchestrator._escape_ps_slot("a'b") == "a''b"


# ---------------------------------------------------------------- live path
@pytest.fixture
def live():
    cmds = []

    def fake_start(self):
        cmds.append(self.command)
        self.on_done(0)

    with patch.object(executor.RunningCommand, "start", fake_start), \
         patch.object(orchestrator.RunningCommand, "start", fake_start):
        assistant = orchestrator.WindowsAIAssistant()

        def go(text):
            cmds.clear()
            assistant._pending = None
            assistant.process_request(text, lambda s: None, lambda c: None)
            for th in threading.enumerate():
                if th is not threading.current_thread() and not th.daemon:
                    th.join(timeout=3)
            assistant._pending = None
            return list(cmds)
        yield go


@pytest.mark.parametrize("prompt", [
    "make a folder called x\u2019; New-Item /tmp/p #",
    "rename a.txt to b\u2019; New-Item /tmp/p #",
    "copy a.txt to D:\\x\u2019; New-Item /tmp/p #",
    "move a.txt to D:\\x\u2019; New-Item /tmp/p #",
])
def test_curly_quote_value_cannot_break_out_of_literal(live, prompt):
    import re
    cmds = live(prompt)
    # asking instead of running is also safe (a rename target with "/" in it is now refused)
    for c in cmds:
        run = re.search("([\u0027\u2018\u2019\u201a\u201b]+); New-Item", c).group(1)
        assert len(run) % 2 == 0, "an odd run of quote characters ends the PowerShell literal early"


@pytest.mark.parametrize("prompt", [
    "is the recycle bin empty",
    "how full is my recycle bin",
])
def test_recycle_bin_question_does_not_empty_it(live, prompt):
    assert not any("Clear-RecycleBin" in c for c in live(prompt))


@pytest.mark.parametrize("prompt", [
    "how do I kill a process",
    "what does it mean to kill a process",
    "i need to learn how to kill a process",
])
def test_kill_howto_question_runs_nothing(live, prompt):
    assert not any("Stop-Process" in c for c in live(prompt))


@pytest.mark.parametrize("prompt", ["lock pc after 10 minutes", "how do i lock my pc"])
def test_lock_with_delay_or_question_does_not_lock_now(live, prompt):
    assert not any("LockWorkStation" in c for c in live(prompt))


@pytest.mark.parametrize("text", ["lock pc after 10 minutes", "lock pc 10 minutes from now", "lock pc in half an hour",
                                  "lock pc in 1h", "lock the pc 5 mins later"])
def test_every_delay_phrasing_is_scheduled(text):
    from extractor import find_time_expression
    hit = find_time_expression(text)
    assert hit and hit[0] > 0 and hit[2].startswith("lock")


def test_duration_words_in_ordinary_sentences_are_not_schedules():
    from extractor import find_time_expression
    assert find_time_expression("the movie is 90 minutes long") is None


# ---------------------------------------------------------------- guards that hold today
@pytest.mark.parametrize("prompt", [
    "make a folder called O'Brien",
    "make a folder called it's; calc",
])
def test_ascii_quote_values_stay_inside_literal(live, prompt):
    for c in live(prompt):
        assert "''" in c


@pytest.mark.parametrize("prompt", ["we should delete the old files", "remind me to delete report.txt",
                                    "delete everything", "delete all of it"])
def test_vague_delete_never_dispatches(live, prompt):
    assert live(prompt) == []


# ---------------------------------------------------------------- double-quote contexts
@pytest.mark.parametrize("q", ['"', "\u201c", "\u201d", "\u201e"])
def test_escape_neutralises_double_quote_characters(q):
    # find "{search_text}" / eventcreate ... /D "{message}" put the value inside a double-quoted region
    assert orchestrator._escape_ps_slot(f"x{q}; calc #") == f"x`{q}; calc #"


@pytest.mark.parametrize("syntax", ['find "{search_text}" {file_path}', 'findstr "{search_text}" {file_path}',
                                    'eventcreate /ID {event_id} /L APPLICATION /T INFORMATION /SO "Custom" /D "{message}"'])
def test_wcl_double_quoted_templates_keep_value_inside_the_string(syntax):
    import re
    names = re.findall(r"\{(\w+)\}", syntax)
    slots = {n: "benign" for n in names}
    slots[names[0] if "search_text" not in names else "search_text"] = 'x"; New-Item /tmp/p #'
    if "message" in names:
        slots["message"] = 'x\u201d; New-Item /tmp/p #'
    cmd = orchestrator._build_powershell_command({"slots": names, "template": syntax}, slots)
    assert '`"; New-Item' in cmd or '`\u201d; New-Item' in cmd


# ---------------------------------------------------------------- process names
@pytest.mark.parametrize("raw,expected", [
    ("a process", None), ("the app", None), ("process", None), ("it", None), ("all", None),
    ("all chrome windows", "chrome"), ("the chrome process", "chrome"), ("a zombie", "zombie"),
    ("notepad", "notepad"), ("Visual Studio Code", "Visual Studio Code"),
])
def test_clean_process_name(raw, expected):
    from extractor import _clean_process_name
    assert _clean_process_name(raw) == expected


@pytest.mark.parametrize("prompt", ["kill a process", "kill the app", "kill the process"])
def test_kill_without_a_real_name_asks_instead_of_running(live, prompt):
    assert live(prompt) == []


def test_end_task_chrome_targets_chrome(live):
    assert live("end task chrome") == ["Stop-Process -Name 'chrome' -Force -ErrorAction SilentlyContinue"]


# ---------------------------------------------------------------- question gate
@pytest.mark.parametrize("text,blocked", [
    ("is the recycle bin empty", True), ("how full is my recycle bin", True), ("how do I kill a process", True),
    ("what does it mean to kill a process", True), ("i need to learn how to kill a process", True),
    ("kill chrome", False), ("delete report.txt", False), ("lock my pc", False), ("can you lock my pc", False),
    ("could you kill chrome please", False), ("empty the recycle bin", False),
])
def test_not_an_order_gate(text, blocked):
    from toki_kg.bridge import not_an_order
    assert bool(not_an_order(text)) is blocked


def test_questions_about_library_commands_do_not_become_prompts(live):
    # "is the recycle bin empty" used to answer "That could match ... Clear-RecycleBin (destructive)"
    assert live("is the recycle bin empty") == []


# ---------------------------------------------------------------- web search first, model only for small talk
@pytest.mark.parametrize("text", ["hi", "hello toki", "thanks", "who are you", "tell me a joke", "good morning"])
def test_small_talk_may_use_the_model(text):
    assert orchestrator._is_small_talk(text)


@pytest.mark.parametrize("text", ["what is the capital of france", "explain recursion", "how do I kill a process",
                                  "is the recycle bin empty", "weather tomorrow", "delete everything now"])
def test_everything_else_goes_to_search_not_the_model(text):
    assert not orchestrator._is_small_talk(text)


def test_model_is_not_called_for_a_graph_miss():
    calls = []
    with patch.object(orchestrator.OllamaRouter, "classify", lambda self, *a, **k: calls.append(1) or {"error": "x"}):
        assistant = orchestrator.WindowsAIAssistant()
        assistant.process_request("what is the capital of france", lambda s: None, lambda c: None)
    assert calls == []


# ---------------------------------------------------------------- rename takes a name, not a path
@pytest.mark.parametrize("prompt", ["rename a.txt to C:\\Windows\\x.txt", "rename a.txt to D:\\..\\Windows\\x",
                                    "rename a.txt to //evil/share/x"])
def test_rename_to_a_path_asks_instead_of_running(live, prompt):
    assert live(prompt) == []


def test_plain_rename_still_works(live):
    assert any("Rename-Item" in c and "'b.txt'" in c for c in live("rename a.txt to b.txt"))
