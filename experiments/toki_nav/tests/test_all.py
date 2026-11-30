import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest
from toki_nav import Engine, Memory, parse, parse_correction, Normalizer
from toki_nav.sim import SettingsSim, NotepadSim, synthetic_tree, N
from toki_nav import match


# ---------------- language ----------------
@pytest.mark.parametrize("text,intent,state", [
    ("Open notification settings", "navigate", None),
    ("Take me to the notification controls", "navigate", None),
    ("Find where I can disable notifications", "navigate", "off"),
    ("I don't want applications bothering me", "set_state", "off"),
    ("Turn off app notifications", "set_state", "off"),
    ("click the save button", "click", None),
    ("type hello world in the text editor", "type", None),
    ("search for wifi", "search", None),
    ("close the dialog", "close", None),
    ("hey toki, please open sound", "navigate", None),
])
def test_intents(text, intent, state):
    i = parse(text)
    assert i.intent == intent and i.state == state

def test_paraphrases_share_key():
    keys = {parse(t).phrase_key for t in ["Open notification settings", "Take me to the notification controls",
            "Find where I can disable notifications", "I don't want applications bothering me", "Turn off app notifications"]}
    assert keys == {"notification"}

def test_type_payload_preserved():
    assert parse('type "Hello World" in the text editor').payload == "Hello World"

def test_correction_parse():
    assert parse_correction("No, I meant notification settings") == "notification settings"
    assert parse_correction("open sound") is None


# ---------------- end to end on fixtures ----------------
@pytest.mark.parametrize("text", ["Open notification settings", "Take me to the notification controls",
                                  "Find where I can disable notifications"])
def test_navigation_paraphrases(text):
    s = SettingsSim(); r = Engine(s).run(text)
    assert r.status == "done" and s.page == "Notifications"

@pytest.mark.parametrize("text", ["I don't want applications bothering me", "Turn off app notifications"])
def test_state_change(text):
    s = SettingsSim(); r = Engine(s).run(text)
    assert r.status == "done" and s.toggles["Notifications"] == "off"

def test_already_in_state_is_noop():
    s = SettingsSim(); r = Engine(s).run("turn on notifications")
    assert r.status == "done" and "already" in r.message

def test_ambiguous_then_scope_resolves():
    n = NotepadSim(); r = Engine(n).run("click close")
    assert r.status == "ambiguous" and len(r.alternatives) >= 2 and not n.closed
    n2 = NotepadSim(); r2 = Engine(n2).run("click close in the title bar")
    assert r2.status == "done" and n2.closed

def test_unexpected_dialog_is_not_guessed():
    n = NotepadSim(); e = Engine(n)
    assert e.run('type "draft" in the text editor').status == "done"
    r = e.run("close notepad")
    assert r.status == "needs_user" and "Don't Save" in r.alternatives and not n.closed

def test_typing_verified():
    n = NotepadSim(); r = Engine(n).run('type "hello" in the editor')
    assert r.status == "done" and n.text == "hello"

def test_flaky_invoke_recovers_with_click():
    s = SettingsSim(); s.fail_next_invoke = 1
    r = Engine(s).run("open notification settings")
    assert r.status == "done" and s.page == "Notifications"

def test_no_match_is_reported_not_guessed():
    n = NotepadSim(); r = Engine(n).run("open the warp drive")
    assert r.status == "no_match" and n.text == "" and not n.closed

def test_destructive_requires_confirmation():
    raw = N("Window", "App", "", [N("Button", "Delete all files", "Del", handle=1), N("Button", "Cancel", "C", handle=2)], handle=0)
    class D:
        app = "x.exe"; hit = []
        def observe(self): return raw
        def perform(self, a, n, p=None): self.hit.append(n.handle); return True
    d = D(); r = Engine(d).run("click all files")
    assert r.status == "needs_confirmation" and d.hit == []


# ---------------- missing accessibility / duplicates / large ----------------
def test_missing_name_matches_by_automation_id():
    raw = N("Window", "W", "", [N("CheckBox", "", "MasterNotificationToggle", toggle="on", handle=1)], handle=0)
    t = Normalizer().normalize(raw)
    c = match.rank(t, parse("turn off notifications"))
    assert c and c[0].node.handle == 1 and c[0].score >= match.ACCEPT

def test_typo_tolerance():
    raw = N("Window", "W", "", [N("ListItem", "Bluetooth & devices", "", handle=1)], handle=0)
    c = match.rank(Normalizer().normalize(raw), parse("open bluetoth"))
    assert c and c[0].node.handle == 1

def test_disabled_element_penalised():
    raw = N("Window", "W", "", [N("Button", "Save", "", enabled=False, handle=1), N("Button", "Save as", "", handle=2)], handle=0)
    c = match.rank(Normalizer().normalize(raw), parse("click save"))
    assert c[0].node.handle == 2

def test_large_tree_finds_target():
    raw = synthetic_tree(3000)
    t = Normalizer().normalize(raw)
    assert len(t) > 2500
    c = match.rank(t, parse("open downloads"))
    assert c[0].node.name == "Downloads"


# ---------------- corrections ----------------
def _wrong_then_correct(db):
    s = SettingsSim(); s.page = "System"
    e = Engine(s, Memory(db))
    r = e.run("open quiet hours")                       # vocabulary the engine does not know
    assert r.status == "no_match"
    out = e.correct("No, I meant focus")
    return s, e, out

def test_correction_learned_and_persists_across_restart(tmp_path):
    db = str(tmp_path / "k.db")
    s, e, out = _wrong_then_correct(db)
    assert out["ok"]
    e.mem.db.close()
    s2 = SettingsSim(); s2.page = "System"
    e2 = Engine(s2, Memory(db))                          # fresh process, same DB
    r = e2.run("open quiet hours")
    assert r.status == "done" and s2.page == "Focus"

def test_provisional_not_used_for_fuzzy_rephrase(tmp_path):
    db = str(tmp_path / "k.db"); _wrong_then_correct(db)
    s = SettingsSim(); s.page = "System"
    r = Engine(s, Memory(db)).run("show quiet hours settings")   # same key after generic strip => exact => allowed
    assert r.status == "done"
    s = SettingsSim(); s.page = "System"
    r = Engine(s, Memory(db)).run("open quiet time")             # different phrase: must NOT inherit unverified alias
    assert s.page != "Focus"

def test_verification_by_second_correction_enables_fuzzy(tmp_path):
    db = str(tmp_path / "k.db"); _wrong_then_correct(db)
    s = SettingsSim(); s.page = "System"; e = Engine(s, Memory(db))
    assert e.run("open quiet hours please").status == "done"      # success credit 1
    s = SettingsSim(); s.page = "System"; e = Engine(s, Memory(db))
    assert e.run("open quiet hours").status == "done"             # success credit 2 -> verified
    assert e.mem.export_training(str(tmp_path / "t.jsonl")) == 1

def test_bad_corrections_rejected():
    s = SettingsSim(); s.page = "System"; e = Engine(s, Memory())
    e.run("open quiet hours")
    assert not e.correct("No, I meant the warp drive")["ok"]      # not in observation
    assert not e.correct(run_id="nope")["ok"]

def test_conflicting_corrections_dont_blindly_flip():
    m = Memory()
    for right in ("ListItem:focus", "ListItem:focus", "ListItem:storage"):
        m.add_correction(app="a", window="w", run_id="r", phrase="quiet hour", instruction="i", wrong_ckey="x",
                         right_ckey=right, right_pkey="p", right_name=right)
    hits = m.lookup("a", "quiet hour")
    assert hits[("ListItem:focus", "p")][0] > hits[("ListItem:storage", "p")][0]

def test_alias_table_is_bounded():
    m = Memory()
    for i in range(700):
        m.add_correction(app="a", window="w", run_id="r", phrase=f"p{i}", instruction="i", wrong_ckey="x",
                         right_ckey=f"k{i}", right_pkey="p", right_name="n")
    assert m.stats()["alias_rows"] <= 500

def test_original_observation_preserved_in_log(tmp_path):
    s = SettingsSim(); s.page = "System"
    e = Engine(s, Memory(str(tmp_path / "k.db"), log_dir=str(tmp_path)))
    r = e.run("open quiet hours")
    rec = e.mem.load_record(r.run_id)
    assert rec["instruction"] == "open quiet hours" and rec["steps"][-1]["obs"]["type"] == "Window"


# ---------------- closing the right thing, once ----------------
class Fake:
    """A window that records every action. changes=False: nothing ever changes on screen."""
    app = "notepad.exe"

    def __init__(self, *kids, title="Untitled - Notepad", changes=True):
        self.kids, self.title, self.changes, self.hit = list(kids), title, changes, []

    def observe(self):
        mark = N("Text", f"state {len(self.hit) if self.changes else 0}", handle="mark")
        return N("Window", self.title, "", self.kids + [mark], handle="win")

    def perform(self, action, node, payload=None):
        self.hit.append((action, node.handle))
        return True


def titlebar():
    return N("TitleBar", "", "", [N("Button", "Close", "Close", handle="title-close")], handle="tb")


def pane(name, handle):
    return N("Pane", name, "", [N("Button", "Close", "", handle=handle)], handle=name)


def test_close_the_tab_closes_only_the_tab():
    n = NotepadSim(); hit = []; orig = n.perform
    n.perform = lambda a, node, p=None: (hit.append(node.handle), orig(a, node, p))[1]
    assert Engine(n).run("close the tab").status == "done"
    assert hit == ["close:tab"]


@pytest.mark.parametrize("text", ["close the sidebar", "close the search panel", "close the panel", "close gmail",
                                  "exit full screen", "close the settings page"])
def test_naming_something_absent_closes_nothing(text):
    d = Fake(titlebar()); r = Engine(d).run(text)
    assert r.status == "no_match" and d.hit == []


def test_named_pane_gets_its_own_close_once():
    d = Fake(titlebar(), pane("Sidebar", "side"), pane("Preview", "prev"))
    r = Engine(d).run("close the sidebar")
    assert r.status == "done" and [h for _, h in d.hit] == ["side"]


@pytest.mark.parametrize("text", ["close", "close the window", "close notepad", "close this app", "close the current window"])
def test_whole_window_uses_its_title_bar_once(text):
    d = Fake(titlebar(), pane("Sidebar", "side"))
    r = Engine(d).run(text)
    assert [h for _, h in d.hit] == ["title-close"]
    assert r.status == "failed" and "still open" in r.message


@pytest.mark.parametrize("changes", [True, False])
def test_no_close_button_asks_the_window_once(changes):
    d = Fake(pane("Sidebar", "side"), changes=changes)
    r = Engine(d).run("close notepad")
    assert d.hit == [("close_window", "win")] and r.status == "failed"


def test_close_that_changes_nothing_does_not_try_another_button():
    d = Fake(pane("Tab strip", "one"), pane("Preview", "two"), changes=False)
    r = Engine(d).run("close the preview")
    assert {h for _, h in d.hit} == {"two"} and r.status == "failed"


def test_close_the_dialog_presses_its_close():
    dialog = N("Window", "About", "", [N("Button", "Close", "", handle="dlg-close")], handle="dlg", modal=True)
    d = Fake(titlebar(), dialog)
    Engine(d).run("close the dialog")
    assert d.hit[0][1] == "dlg-close" and all(h == "dlg-close" for _, h in d.hit)


# ---------------- related words are not the same control ----------------
@pytest.mark.parametrize("text,button", [
    ("open the store", "Save"), ("click keep", "Save"), ("click sleep", "Power"), ("click battery", "Power"),
    ("click mute", "Volume"), ("click brightness", "Display"), ("click upgrade", "Update"),
    ("open profile", "Account"), ("open wallpaper", "Personalization"), ("click alert", "Notifications"),
])
def test_wrong_synonym_does_not_click(text, button):
    d = Fake(N("Button", button, "", handle=1))
    r = Engine(d).run(text)
    assert r.status == "no_match" and d.hit == []


# ---------------- destructive controls are never reached without asking ----------------
@pytest.mark.parametrize("text", ["turn off account", "disable account", "click account", "select account"])
def test_destructive_asks_however_it_is_reached(text):
    d = Fake(N("ListItem", "Delete account", "", handle=1))
    r = Engine(d).run(text)
    assert r.status == "needs_confirmation" and d.hit == []


def test_saying_one_destructive_word_does_not_allow_another():
    d = Fake(N("Button", "Reset and delete account", "", handle=1))
    assert Engine(d).run("click reset account").status == "needs_confirmation" and d.hit == []


def test_asking_to_delete_is_allowed():
    d = Fake(N("Button", "Delete account", "", handle=1))
    Engine(d).run("click delete account")
    assert d.hit and d.hit[0][1] == 1


# ---------------- a slow window is waited for, not pressed again ----------------
class Slow(Fake):
    """The effect of the first action only shows after a few looks (like a real dialog opening)."""
    def __init__(self, *kids, after=3, **kw):
        super().__init__(*kids, **kw)
        self.after, self.looks = after, 0

    def observe(self):
        if self.hit:
            self.looks += 1
        mark = N("Text", f"state {int(self.looks >= self.after)}", handle="mark")
        return N("Window", self.title, "", self.kids + [mark], handle="win")


@pytest.mark.parametrize("text,button", [("click save", "Save"), ("close notepad", None)])
def test_slow_window_is_acted_on_once(text, button):
    d = Slow(N("Button", button, "", handle=1) if button else titlebar())
    Engine(d).run(text)
    assert len(d.hit) == 1


def test_close_that_never_shows_gets_one_real_click_and_no_more():
    d = Fake(titlebar(), changes=False)
    r = Engine(d, settle=0.2).run("close notepad")
    assert d.hit == [("invoke", "title-close"), ("click", "title-close")] and r.status == "failed"
