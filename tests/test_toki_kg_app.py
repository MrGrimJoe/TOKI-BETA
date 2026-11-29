"""
The app side of the toki_kg wiring: the poem.txt decision inside orchestrator._dispatch, and the router wrappers
keeping the attributes the app reads off its router. Needs the app's own dependencies (PyQt6, kuzu); skipped without.

Author: MrMIB
"""
from unittest.mock import patch

import pytest

orchestrator = pytest.importorskip("orchestrator")


def _generate(assistant, prompt):
    return assistant._dispatch(
        "GENERATE_FILE", prompt, {}, "context",
        on_output=lambda l: None, on_done=lambda c: None,
        on_thinking_token=None, on_generate_token=lambda t: None, on_generate_done=lambda p, e: None)


def test_write_a_poem_makes_an_empty_named_file_and_says_it_cannot_generate():
    assistant = orchestrator.WindowsAIAssistant()
    try:
        with patch.object(assistant.generator, "generate_and_save") as gen, \
                patch.object(assistant, "_dispatch", wraps=assistant._dispatch) as spy:
            result = _generate(assistant, "write me a poem about love")
        gen.assert_not_called()
        assert any(c.args[0] == "MAKE_FILE" and c.args[2]["path"].endswith("poem.txt") for c in spy.call_args_list[1:])
        assert "can't generate content just yet" in result["response"]
        assert "poem.txt" in result["response"]
    finally:
        assistant.shutdown()


def test_generation_env_switch_restores_the_generator(monkeypatch):
    monkeypatch.setenv("TOKI_GENERATION", "1")
    assistant = orchestrator.WindowsAIAssistant()
    try:
        with patch.object(assistant.generator, "generate_and_save") as gen:
            _generate(assistant, "create a function called calculator")
        gen.assert_called_once()
    finally:
        assistant.shutdown()


@pytest.mark.parametrize("mode", ["legacy", "shadow", "kg"])
def test_the_assistant_builds_in_every_router_mode(monkeypatch, mode):
    monkeypatch.setenv("TOKI_ROUTER", mode)
    assistant = orchestrator.WindowsAIAssistant()
    try:
        assert assistant.graph_router is None or hasattr(assistant.graph_router, "classify_or_ask")
        assert assistant.wcl_resolver is None or hasattr(assistant.wcl_resolver, "resolve")
        if assistant.wcl_resolver is not None:
            assert assistant.wcl_resolver.resolve("get-volume")["status"] in ("RESOLVED", "AMBIGUOUS", "UNRESOLVED")
    finally:
        assistant.shutdown()


def test_by_default_the_assistant_talks_to_toki_kg(monkeypatch):
    """The point of the wiring: with no environment variables set, toki_kg answers first (router and WCL)."""
    monkeypatch.delenv("TOKI_ROUTER", raising=False)
    monkeypatch.delenv("TOKI_WCL", raising=False)
    assistant = orchestrator.WindowsAIAssistant()
    try:
        assert assistant.router_mode == "kg"
        assert assistant.graph_router.toki_mode == "kg"
        assert assistant.graph_router.classify("what time is it") == {"intent": "GET_TIME"}
        assert assistant.wcl_resolver is not None
        assert getattr(assistant.wcl_resolver, "toki_mode", "kg") == "kg"
        assert assistant.wcl_resolver.resolve("get-volume")["command"] == "Get-Volume"
    finally:
        assistant.shutdown()


def test_legacy_mode_switches_toki_kg_off(monkeypatch):
    monkeypatch.setenv("TOKI_ROUTER", "legacy")
    assistant = orchestrator.WindowsAIAssistant()
    try:
        assert assistant.router_mode == "legacy"
    finally:
        assistant.shutdown()
