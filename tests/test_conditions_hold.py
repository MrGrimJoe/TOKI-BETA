"""An order that carries a condition must not run straight away, and a battery watch must run its action when it fires.
PowerShell is mocked: nothing here runs."""
import threading
import time
from unittest.mock import patch

import pytest

import apis
import condition_checker
import executor
import orchestrator
from condition_checker import action_part
from extractor import condition_clause


@pytest.mark.parametrize("text", [
    "lock my pc when the battery is low", "lock my pc if i am idle", "as soon as chrome closes lock my pc",
    "whenever i plug in the charger lock my pc", "unless i say otherwise, empty the recycle bin",
    "empty the recycle bin unless it has files from today", "kill chrome when i am done",
    "kill chrome once the video ends", "delete report.txt when you are done", "after the update lock my pc",
    "in case the battery dies lock my pc", "hey, when the battery is low, lock my pc",
    "should the battery get low, lock my pc", "kill chrome before i start the game", "turn off wifi while the download runs",
    "lock my pc until the battery is full", "Lock my PC If I am idle",
])
def test_conditions_are_found(text):
    assert condition_clause(text)


@pytest.mark.parametrize("text", [
    "lock my pc", "kill chrome if you can", "lock my pc when you get a chance", "delete report.txt if possible",
    "empty the recycle bin once more", "open once human", "open Before Sunrise", 'delete "if only.txt"',
    "delete what-if.txt", "move before.txt to D:\\after", "check if chrome is running", "tell me if the battery is low",
    "find files modified after monday", "don't open the editor's notes",
])
def test_ordinary_wording_is_not_a_condition(text):
    assert condition_clause(text) is None


@pytest.mark.parametrize("whole, action", [
    ("if the battery is low, lock my pc", "lock my pc"),
    ("battery is low, lock my pc", "lock my pc"),
    ("lock my pc when the battery is low", "lock my pc"),
    ("when my laptop battery gets low then lock my pc", "lock my pc"),
    ("if fully charged lock my pc", "lock my pc"),
    ("lock my pc, if battery is full.", "lock my pc"),
    ("if battery is low", ""),
])
def test_only_the_action_is_left_to_run(whole, action):
    assert action_part(whole) == action


@pytest.fixture
def live(monkeypatch):
    cmds = []

    def fake_start(self):
        cmds.append(self.command)
        self.on_done(0)

    monkeypatch.setattr(condition_checker.ConditionPoller, "POLL_INTERVAL_SECONDS", 0.05)
    with patch.object(executor.RunningCommand, "start", fake_start), \
         patch.object(orchestrator.RunningCommand, "start", fake_start), \
         patch.object(orchestrator.OllamaRouter, "classify", lambda self, *a, **k: {"error": "no model"}), \
         patch.object(apis.WebSearchAPI, "search", lambda self, *a, **k: "searched"):  # never open a browser
        assistant = orchestrator.WindowsAIAssistant()

        def go(text, fresh=True):
            cmds.clear()
            if fresh:
                assistant._pending = None
            result = assistant.process_request(text, lambda s: None, lambda c: None)
            for th in threading.enumerate():
                if th is not threading.current_thread() and not th.daemon:
                    th.join(timeout=3)
            return list(cmds), result
        go.assistant, go.cmds = assistant, cmds
        try:
            yield go
        finally:
            assistant.shutdown()


@pytest.mark.parametrize("said", [
    "lock my pc when the battery is low", "lock my pc if i am idle", "empty the recycle bin unless it has files",
    "kill chrome when i am done", "delete report.txt when you are done", "hey, when the battery is low, lock my pc",
    "lock my pc in 10 minutes if i am idle", "lock my pc and kill chrome if i am idle",
    "kill chrome and then lock my pc when the download finishes", "click ok if it appears",
])
def test_conditional_order_runs_nothing_and_says_why(live, said):
    cmds, result = live(said)
    assert cmds == [] and "condition" in result["response"]
    assert live.assistant._pending is None and not live.assistant.scheduler.list_active()


@pytest.mark.parametrize("said, command", [
    ("lock my pc", "rundll32.exe user32.dll,LockWorkStation"),
    ("lock my pc when you get a chance", "rundll32.exe user32.dll,LockWorkStation"),
    ("kill chrome if you can", "Stop-Process -Name 'chrome' -Force -ErrorAction SilentlyContinue"),
])
def test_plain_and_softened_orders_still_run(live, said, command):
    assert live(said)[0] == [command]


def test_next_order_after_a_held_one_runs(live):
    live("lock my pc if i am idle")
    assert live("lock my pc", fresh=False)[0] == ["rundll32.exe user32.dll,LockWorkStation"]


@pytest.mark.parametrize("answer", ["if the battery is low, lock my pc", "lock my pc when the battery is low",
                                    "battery is low lock my pc"])
def test_battery_watch_runs_the_action_once_when_it_fires(live, monkeypatch, answer):
    low = threading.Event()
    for phrase in list(condition_checker.CHECKABLE_CONDITIONS):
        monkeypatch.setitem(condition_checker.CHECKABLE_CONDITIONS, phrase, low.is_set)
    live("if the battery is low, lock my pc")
    cmds, result = live(answer, fresh=False)
    assert result.get("watch_id") and cmds == []
    time.sleep(0.3)
    assert live.cmds == []                      # not before the condition is true
    low.set()
    end = time.time() + 5
    while not live.cmds and time.time() < end:
        time.sleep(0.05)
    time.sleep(0.3)
    assert live.cmds == ["rundll32.exe user32.dll,LockWorkStation"]
