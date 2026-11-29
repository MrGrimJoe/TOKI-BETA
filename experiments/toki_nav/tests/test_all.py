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
