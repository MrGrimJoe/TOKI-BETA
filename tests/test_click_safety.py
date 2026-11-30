"""Clicking carefully: ask when two controls tie, say so when a click changes nothing, and confirm a taught target
before trusting it. Fake pywinauto tree and mouse: nothing is clicked."""
import sys
import types
from unittest.mock import MagicMock

import pytest

import app_control
import orchestrator
from app_control import AppController, AskUser, resolve_target
from target_memory import TargetMemory


class Rect:
    def __init__(self, left, top, right, bottom):
        self.left, self.top, self.right, self.bottom = left, top, right, bottom


class Elem:
    def __init__(self, ctrl_type, name, x=0, y=0, w=80, h=30):
        self.element_info = types.SimpleNamespace(control_type=ctrl_type, name=name, class_name="C")
        self.box = (x, y, x + w, y + h)

    def is_visible(self):
        return True

    def is_enabled(self):
        return True

    def rectangle(self):
        return Rect(*self.box)


class Screen:
    """The focused window plus a mouse that can be told to change it."""

    def __init__(self, *elems):
        self.elems, self.title, self.clicks, self.typed = list(elems), "App", [], []
        self.on_click = None

    def wait(self, *a, **k):
        return self

    def descendants(self):
        return list(self.elems)

    def window_text(self):
        return self.title

    def click(self, button="left", coords=(0, 0)):
        self.clicks.append(coords)
        if self.on_click:
            self.on_click()

    def opens_something(self):
        self.elems.append(Elem("Text", f"result {len(self.clicks)}", y=500))


@pytest.fixture
def setup(monkeypatch, tmp_path):
    def make(*elems, changes=True):
        screen = Screen(*elems)
        if changes:
            screen.on_click = screen.opens_something

        class Desktop:
            def __init__(self, backend=None):
                pass

            def window(self, **kw):
                return screen

            def windows(self):
                return []

        mouse = types.ModuleType("pywinauto.mouse")
        mouse.click = screen.click
        keyboard = types.ModuleType("pywinauto.keyboard")
        keyboard.send_keys = lambda s, **kw: screen.typed.append(s)
        monkeypatch.setitem(sys.modules, "pywinauto.mouse", mouse)
        monkeypatch.setitem(sys.modules, "pywinauto.keyboard", keyboard)
        monkeypatch.setattr(app_control, "_PYWINAUTO_AVAILABLE", True)
        monkeypatch.setattr(app_control, "_comtypes", MagicMock())
        monkeypatch.setattr(app_control, "_Desktop", Desktop)
        monkeypatch.setattr(app_control, "_CLICK_SETTLE_SECONDS", (0, 0))
        monkeypatch.setattr(app_control, "_ocr_find_text_on_screen", lambda *a, **k: None)
        monkeypatch.setattr(app_control, "_target_memory", TargetMemory(path=tmp_path / "learned.json"))
        return screen
    return make


def two_closes():
    return Elem("Button", "Close", x=900, y=0), Elem("Button", "Close", x=200, y=60)


# ── ties ─────────────────────────────────────────────────────────────────

def test_tie_asks_and_does_not_click(setup):
    screen = setup(*two_closes())
    ctrl = AppController()
    answer = ctrl.click("close")
    assert "Which one?" in answer and '1) "Close" button' in answer and '2) "Close" button' in answer
    assert screen.clicks == []


@pytest.mark.parametrize("points, side", [([(900, 0), (950, 0)], "left"), ([(900, 0), (900, 40)], "top")])
def test_choices_never_read_the_same(setup, points, side):
    screen = setup(*(Elem("Button", "Filter", x=x, y=y) for x, y in points))
    screen.rectangle = lambda: Rect(0, 0, 1000, 1000)
    lines = AppController().click("filter").splitlines()[1:3]
    assert lines[0].endswith(f"(1st from the {side})") and lines[1].endswith(f"(2nd from the {side})")


@pytest.mark.parametrize("reply, point", [("1", (940, 15)), ("2", (240, 75)), ("the second one", (240, 75)),
                                          ("number two", (240, 75)), ("last", (240, 75)), ("#1.", (940, 15))])
def test_answer_clicks_the_chosen_one(setup, reply, point):
    screen = setup(*two_closes())
    ctrl = AppController()
    ctrl.click("close")
    assert ctrl.answer_pending(reply).startswith('Clicked "Close"')
    assert screen.clicks == [point] and ctrl.pending_click is None


@pytest.mark.parametrize("reply", ["3", "0", "open notepad", "yes", "what time is it"])
def test_anything_else_drops_the_question(setup, reply):
    screen = setup(*two_closes())
    ctrl = AppController()
    ctrl.click("close")
    assert ctrl.answer_pending(reply) is None
    assert ctrl.answer_pending("1") is None and screen.clicks == []


def test_no_cancels(setup):
    screen = setup(*two_closes())
    ctrl = AppController()
    ctrl.click("close")
    assert "not clicking" in ctrl.answer_pending("no")
    assert screen.clicks == []


def test_old_question_cannot_click(setup):
    screen = setup(*two_closes())
    ctrl = AppController()
    ctrl.click("close")
    ctrl.pending_click["at"] -= 1000
    assert ctrl.answer_pending("1") is None and screen.clicks == []


def test_changed_screen_is_not_clicked(setup):
    screen = setup(*two_closes())
    ctrl = AppController()
    ctrl.click("close")
    screen.elems.append(Elem("Button", "Close", x=500, y=400))
    assert "screen changed" in ctrl.answer_pending("1")
    assert screen.clicks == []


def test_moved_window_still_clicks_the_new_position(setup):
    screen = setup(*two_closes())
    ctrl = AppController()
    ctrl.click("close")
    screen.elems = [Elem("Button", "Close", x=950, y=50), Elem("Button", "Close", x=250, y=110)]
    ctrl.answer_pending("1")
    assert screen.clicks == [(990, 65)]


def test_label_inside_its_own_button_is_not_a_second_choice(setup):
    screen = setup(Elem("Button", "Save", w=100, h=40), Elem("Text", "Save", x=10, y=10, w=50, h=20))
    assert AppController().click("save").startswith('Clicked "Save"')
    assert screen.clicks == [(50, 20)]


def test_invisible_duplicate_is_not_a_choice(setup):
    screen = setup(Elem("Button", "Save", w=0, h=0), Elem("Button", "Save", x=300))
    assert AppController().click("save").startswith('Clicked "Save"')
    assert screen.clicks == [(340, 15)]


def test_typing_asks_then_types(setup):
    screen = setup(Elem("Edit", "Search"), Elem("Edit", "Search", y=300))
    ctrl = AppController()
    assert "Which one?" in ctrl.type_text("search", "cats")
    assert screen.typed == []
    assert ctrl.answer_pending("2").startswith('Typed into "Search"')
    assert screen.typed == ["cats"] and screen.clicks == [(40, 315)]


# ── did the click do anything? ───────────────────────────────────────────

def test_click_that_changes_nothing_is_reported(setup):
    screen = setup(Elem("Button", "Apply"), changes=False)
    assert AppController().click("apply") == 'I clicked "Apply", but nothing on screen seemed to change.'
    assert len(screen.clicks) == 1  # never retried


@pytest.mark.parametrize("change", [
    lambda s: s.opens_something(),
    lambda s: setattr(s, "title", "Other"),
    lambda s: s.elems.clear(),
])
def test_visible_changes_count(setup, change):
    screen = setup(Elem("Button", "Apply"), changes=False)
    screen.on_click = lambda: change(screen)
    assert AppController().click("apply").startswith('Clicked "Apply"')


def test_checkbox_state_counts_as_a_change(setup):
    box = Elem("CheckBox", "Wrap")
    box.state = 0
    box.get_toggle_state = lambda: box.state
    screen = setup(box, changes=False)
    screen.on_click = lambda: setattr(box, "state", 1)
    assert AppController().click("wrap").startswith('Clicked "Wrap"')


@pytest.mark.parametrize("elem, kwargs", [(Elem("Edit", "Name"), {}), (Elem("Button", "Name"), {"right": True})])
def test_text_boxes_and_right_clicks_are_not_checked(setup, elem, kwargs):
    setup(elem, changes=False)
    assert AppController().click("name", **kwargs).startswith('Clicked "Name"')


def test_unreadable_window_afterwards_counts_as_changed(setup):
    screen = setup(Elem("Button", "Quit"), changes=False)

    def gone():
        screen.descendants = MagicMock(side_effect=RuntimeError("window closed"))
    screen.on_click = gone
    assert AppController().click("quit").startswith('Clicked "Quit"')


def test_the_window_is_pinned_before_the_click(setup, monkeypatch):
    """After the click, "the active window" may be something else or nothing; the check must not look it up again."""
    screen = setup(Elem("Button", "Apply"), changes=False)
    looked_up = []

    class Spec:
        def __getattr__(self, name):
            looked_up.append(name)
            return getattr(screen, name)

        def wrapper_object(self):
            return screen
    monkeypatch.setattr(app_control, "_get_focused_window", lambda: Spec())
    monkeypatch.setattr(app_control, "_get_focused_window_title", lambda: "App")
    monkeypatch.setattr(app_control, "resolve_target", lambda d: ((40, 15, "Apply"), None))
    assert "nothing on screen" in AppController().click("apply")
    assert looked_up == []


def test_a_new_title_is_enough_without_reading_the_whole_window(setup):
    screen = setup(Elem("Button", "Apply"), changes=False)
    reads = []
    original = screen.descendants
    screen.descendants = lambda: (reads.append(1), original())[1]
    screen.on_click = lambda: setattr(screen, "title", "Other")
    assert AppController().click("apply").startswith("Clicked")
    assert len(reads) == 2  # finding the control, and the look before the click


# ── taught targets earn trust ────────────────────────────────────────────

DESC, NAME = "the funky little icon in the corner", "IconGlyph9F"


def taught(proven=False):
    entry = {"name": NAME, "control_type": "Button", "class_name": "C"}
    if proven is not None:
        entry["proven"] = proven
    app_control._target_memory.remember("App", DESC, entry)


def test_new_teaching_is_confirmed_once_then_trusted(setup):
    screen = setup(Elem("Button", NAME))
    taught()
    ctrl = AppController()
    assert "Click it? (yes/no)" in ctrl.click(DESC)
    assert screen.clicks == []
    assert ctrl.answer_pending("yes").startswith("Clicked")
    match, reason = resolve_target(DESC)
    assert reason is None and match[2] == NAME


def test_saying_no_forgets_it(setup):
    screen = setup(Elem("Button", NAME))
    taught()
    ctrl = AppController()
    ctrl.click(DESC)
    assert "forgotten" in ctrl.answer_pending("no")
    assert app_control._target_memory.get("App", DESC) is None and screen.clicks == []


@pytest.mark.parametrize("proven", [True, None])  # None: saved before the flag existed
def test_trusted_entries_click_straight_away(setup, proven):
    screen = setup(Elem("Button", NAME))
    taught(proven)
    assert AppController().click(DESC).startswith("Clicked")
    assert len(screen.clicks) == 1


def test_trusted_entry_that_does_nothing_is_confirmed_again(setup):
    setup(Elem("Button", NAME), changes=False)
    taught(True)
    ctrl = AppController()
    assert "nothing on screen" in ctrl.click(DESC)
    assert isinstance(resolve_target(DESC)[1], AskUser)


def test_confirmed_click_that_does_nothing_stays_unproven(setup):
    setup(Elem("Button", NAME), changes=False)
    taught()
    ctrl = AppController()
    ctrl.click(DESC)
    assert "nothing on screen" in ctrl.answer_pending("yes")
    assert app_control._target_memory.get("App", DESC)["proven"] is False


# ── through the assistant ────────────────────────────────────────────────

def test_question_and_answer_through_the_assistant(setup):
    screen = setup(*two_closes())
    assistant = orchestrator.WindowsAIAssistant()
    try:
        asked = assistant.process_request("click close", lambda s: None, lambda c: None)
        assert "Which one?" in asked["response"] and asked["thinking"] == "" and screen.clicks == []
        done = assistant.process_request("2", lambda s: None, lambda c: None)
        assert done["response"] == "Done." and screen.clicks == [(240, 75)]
    finally:
        assistant.shutdown()


def test_chain_stops_at_the_question(setup):
    screen = setup(*two_closes(), Elem("Button", "Apply", y=300))
    assistant = orchestrator.WindowsAIAssistant()
    try:
        result = assistant.process_request("click close and then click apply", lambda s: None, lambda c: None)
        assert "Which one?" in result["response"] and screen.clicks == []
        assert isinstance(assistant.app_controller.pending_click, dict)
    finally:
        assistant.shutdown()
