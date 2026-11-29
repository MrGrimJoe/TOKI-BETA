"""Polite requests are orders; casual greetings are not web searches. PowerShell is mocked: nothing here runs."""
import threading
from unittest.mock import patch

import pytest

import apis
import executor
import orchestrator
from extractor import canned_reply, polite_order


@pytest.mark.parametrize("said, order", [
    ("can you lock my pc?", "lock my pc"),
    ("Hey Toki, could you please kill chrome?", "kill chrome"),
    ("could you kill chrome please", "kill chrome"),
    ("will you open notepad?!", "open notepad"),
    ("can you make a folder called Homework?", "make a folder called Homework"),
])
def test_polite_request_becomes_the_plain_order(said, order):
    assert polite_order(said) == order


@pytest.mark.parametrize("text", [
    "can you lock my pc if the battery is low?", "can you not delete report.txt?", "could you never kill chrome",
    "can't you just kill chrome?", "would you ever delete my files?", "can you tell me how to kill a process?",
    "can you even kill a process?", "can you hear me?", "can i delete report.txt?", "should you lock my pc?",
    "kill chrome?", "is the recycle bin empty?",
])
def test_everything_else_is_left_as_typed(text):
    assert polite_order(text) == text


@pytest.fixture
def live():
    cmds = []

    def fake_start(self):
        cmds.append(self.command)
        self.on_done(0)

    with patch.object(executor.RunningCommand, "start", fake_start), \
         patch.object(orchestrator.RunningCommand, "start", fake_start), \
         patch.object(orchestrator.OllamaRouter, "classify", lambda self, *a, **k: {"error": "no model"}), \
         patch.object(apis.WebSearchAPI, "search", lambda self, *a, **k: "searched"):  # never open a browser
        assistant = orchestrator.WindowsAIAssistant()

        def go(text):
            cmds.clear()
            assistant._pending = None
            result = assistant.process_request(text, lambda s: None, lambda c: None)
            for th in threading.enumerate():
                if th is not threading.current_thread() and not th.daemon:
                    th.join(timeout=3)
            return list(cmds), result
        try:
            yield go
        finally:
            assistant.shutdown()


@pytest.mark.parametrize("said, command", [
    ("can you lock my pc?", "rundll32.exe user32.dll,LockWorkStation"),
    ("can you kill chrome?", "Stop-Process -Name 'chrome' -Force -ErrorAction SilentlyContinue"),
    ("kill chrome please", "Stop-Process -Name 'chrome' -Force -ErrorAction SilentlyContinue"),
    ("kill chrome for me", "Stop-Process -Name 'chrome' -Force -ErrorAction SilentlyContinue"),
    ("could you empty the recycle bin please?", "Clear-RecycleBin -Force"),
])
def test_polite_order_runs(live, said, command):
    assert live(said)[0] == [command]


@pytest.mark.parametrize("said", [
    "can you lock my pc if the battery is low?", "can you not kill chrome?", "would you ever empty the recycle bin?",
    "can you tell me how to kill a process?", "kill chrome?",
])
def test_conditions_negations_and_questions_run_nothing(live, said):
    assert live(said)[0] == []


@pytest.mark.parametrize("text", [
    "hello there", "hi there", "hey toki", "thanks a lot", "thank you so much", "how are you doing today",
    "good job", "nice work", "good morning", "good night", "what's up", "see you",
])
def test_casual_chat_gets_an_instant_reply(live, text):
    assert canned_reply(text)
    cmds, result = live(text)
    assert cmds == [] and result["kind"] == "chat" and result["response"]


@pytest.mark.parametrize("text", [
    "good morning, open notepad", "hello there what is the weather", "thanks a lot of files are missing",
    "nice to know how to kill a process", "great, delete report.txt",
])
def test_greeting_followed_by_content_is_not_swallowed(text):
    assert canned_reply(text) is None
