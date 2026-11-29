"""
toki_kg.wcl (pure-Python Windows Command Library resolver) and the priority rules between the app's own intents
and the library. Author: MrMIB
"""
import re
from pathlib import Path

import pytest

from toki_kg.bridge import KgRouter, WclKgFirst, WclShadow, make_wcl_resolver
from toki_kg.wcl import WclResolver

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def wcl():
    r = WclResolver()
    if r.conn is None:
        pytest.skip("wcl_kg/windows_command_library.widened.json not present")
    return r


def test_library_loads_all_commands(wcl):
    assert len(wcl.commands) == 1160


def test_every_library_example_resolves_to_its_own_command_or_is_ambiguous(wcl):
    """The library's own 2,133 example phrasings: never a different command, never unresolved."""
    wrong = []
    for c in wcl.commands:
        for e in c.get("examples", []):
            x = wcl.resolve(e["user_input"])
            if x["status"] == "RESOLVED":
                ok = x["command"] == c["name"]
            elif x["status"] == "AMBIGUOUS":
                ok = c["name"] in [a[0] for a in x["candidates"]]
            else:
                ok = False
            if not ok:
                wrong.append((e["user_input"], c["name"], x.get("command")))
    assert not wrong, wrong[:10]


def test_result_shape_matches_the_kuzu_resolver(wcl):
    x = wcl.resolve("get-volume")
    assert x["status"] == "RESOLVED" and x["command"] == "Get-Volume"
    assert set(x) >= {"tier", "syntax", "danger_level", "requires_admin", "requires_confirmation", "category"}


def test_value_is_cut_out_of_a_single_variable_command(wcl):
    x = wcl.resolve("stop the print spooler service")
    assert x["status"] == "RESOLVED" and x["command"] == "Stop-Service" and x["stripped_value"] == "print spooler"


@pytest.mark.parametrize("text", ["format the usb drive & del c:", "stop service spooler; format c:",
                                  "stop service spooler | out-file x", "stop service `whoami`"])
def test_shell_syntax_never_reaches_a_command_line(wcl, text):
    assert wcl.resolve(text)["status"] != "RESOLVED"


@pytest.mark.parametrize("text", ["which files contain the word budget", "write a python script that sorts a list",
                                  "start a fresh text file", "zzzz qqqq"])
def test_one_word_tools_do_not_swallow_sentences(wcl, text):
    assert wcl.resolve(text)["status"] != "RESOLVED"


def test_a_fuzzy_or_synonym_guess_never_auto_picks_a_destructive_command(wcl):
    for c in wcl.commands:
        if c["danger_level"] != "destructive" or not c["aliases"]:
            continue
        alias = c["aliases"][0]
        typo = alias[:-1] + ("x" if alias[-1] != "x" else "y")
        x = wcl.resolve(typo)
        assert not (x["status"] == "RESOLVED" and x["tier"] in (1, 4) and x["command"] == c["name"] and typo != alias
                    and x.get("tier") == 4), (typo, x)


# ---- who owns a message: the app's intents or the library ------------------------------------------------
@pytest.fixture(scope="module")
def kg():
    k = KgRouter(user_db=":memory:")
    if k.wcl is None:
        pytest.skip("library not present")
    return k


@pytest.mark.parametrize("text,intent", [("take a screenshot", "TAKE_SCREENSHOT"), ("open task manager", "OPEN_TASK_MANAGER"),
                                         ("lock the workstation", "LOCK_WORKSTATION"), ("empty my recycle bin", "EMPTY_RECYCLE_BIN"),
                                         ("unzip this archive", "EXTRACT_SELECTED_FILE"), ("delete notes.txt", "DELETE_ITEM"),
                                         ("resize this image to 50%", "RESIZE_SELECTED_FILE")])
def test_the_apps_own_intents_keep_priority(kg, text, intent):
    assert kg.classify(text) == {"intent": intent}


@pytest.mark.parametrize("text", ["Remove file share", "Resize partition", "Delete file share access control entry",
                                  "Create storage file server"])
def test_a_bare_library_phrase_is_not_grabbed_by_a_file_intent(kg, text):
    assert kg.classify(text) is None


def test_no_app_phrasing_from_the_eval_sets_is_handed_to_the_library(kg):
    from toki_kg.eval import blind_set, blind_set2, blind_set3, blind_set4, heldout_set
    lost = []
    for ds in (heldout_set, blind_set, blind_set2, blind_set3, blind_set4):
        for text, intent in ds.POSITIVES:
            r = kg.it.interpret(text)
            if r.status == "dispatch" and kg._library_owns(text, r):
                lost.append((text, r.intent))
    assert not lost, lost


def test_orchestrator_still_asks_the_library_only_when_the_intents_miss():
    """Structural guard for the priority order: the library is consulted only if classification is None."""
    src = (ROOT / "orchestrator.py").read_text(encoding="utf-8")
    assert re.search(r"if classification is None and self\.wcl_resolver is not None:\s*\n\s*wcl_result = self\.wcl_resolver\.resolve", src)
    assert "toki_kg.bridge import make_wcl_resolver" in src and "toki_kg.bridge import make_router" in src


# ---- wrappers ----------------------------------------------------------------------------------------------
class FakeKuzu:
    conn = object()
    closed = False

    def resolve(self, q):
        return {"status": "UNRESOLVED", "tier": None, "loose_candidates": []}

    def close(self):
        self.closed = True

    def loose_search(self, q, limit=8):
        return ["x"]


def test_wcl_shadow_returns_the_kuzu_answer_and_logs_differences(tmp_path, wcl):
    log = tmp_path / "l.jsonl"
    w = make_wcl_resolver(FakeKuzu(), mode="shadow", log_path=str(log))
    assert isinstance(w, WclShadow)
    assert w.resolve("get-volume")["status"] == "UNRESOLVED"          # the old answer is what the app sees
    assert "Get-Volume" in log.read_text()
    assert w.loose_search("x") == ["x"]                                # everything else delegates


def test_wcl_kg_first_falls_back_to_kuzu_on_a_miss(wcl):
    w = make_wcl_resolver(FakeKuzu(), mode="kg")
    assert isinstance(w, WclKgFirst)
    assert w.resolve("get-volume")["command"] == "Get-Volume"
    assert w.resolve("zzzz qqqq")["status"] == "UNRESOLVED"


def test_without_kuzu_the_pure_python_resolver_is_used_on_its_own(wcl):
    assert isinstance(make_wcl_resolver(None), WclResolver)
    assert make_wcl_resolver(None, mode="legacy") is None


# ---- bugs the full-suite check found in the first version ---------------------------------------------------
def test_a_file_name_keeps_its_dot(wcl):
    x = wcl.resolve("view more notes.txt")
    assert x["status"] == "RESOLVED" and x["command"] == "more" and x["stripped_value"] == "notes.txt"


def test_the_value_is_what_was_typed_without_the_article(wcl):
    assert wcl.resolve("stop the print spooler service")["stripped_value"] == "print spooler"


def test_a_pipeline_fragment_is_never_filled_in_from_a_sentence(wcl):
    """'search the web for cats' used to resolve to `| Where-Object { ... }`."""
    assert wcl.resolve("search the web for cats")["status"] != "RESOLVED"


def test_code_taking_commands_are_never_given_a_value_from_a_sentence(wcl):
    from toki_kg.wcl import CODE_VARS, _vars
    code_cmds = [c for c in wcl.commands if set(_vars(c["syntax"])) & CODE_VARS]
    assert code_cmds
    for c in code_cmds:
        for a in c["aliases"][:2]:
            x = wcl.resolve(f"{a} something to run")
            assert not (x["status"] == "RESOLVED" and x["command"] == c["name"] and x.get("stripped_value")), (a, x)


def test_a_path_variable_does_not_take_a_sentence(wcl):
    assert wcl.resolve("view more my vacation plans for the summer")["status"] != "RESOLVED"
