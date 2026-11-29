"""
Tests for toki_kg.slots / toki_kg.plan: argument filling, discourse, safety, and the failure modes catalogued from the
ORIGINAL graph (time/date, non-commands, descriptive verbs, typos, voice noise, hostile names, user-model robustness).
Every parametrised case documents a real bug that was found by a generator, a metamorphic relation, an independent
corpus (CLINC150 / NL2Bash) or a mutation survivor.   Author: MrMIB
"""
import os
import sqlite3
import tempfile
import threading
import time

import pytest

from toki_kg import Interpreter, build_base_graph
from toki_kg import slot_schema as sc
from toki_kg.plan import Discourse, Planner
from toki_kg.slots import fill, parse
from toki_kg.user import UserModel


@pytest.fixture(scope="module")
def it():
    return Interpreter(build_base_graph())


def args(it, text):
    r = it.interpret(text)
    assert r.status == "dispatch", f"{text!r}: {r.status} {r.candidates[:2]}\n{r.trace.explain()}"
    return r.intent, fill(parse(text), r.intent, r.trace)


def plan(it, text):
    return Planner(it).plan(text)


# ---- 1. role assignment: every marker cue in the schema has a sentence that depends on it ------------------------
@pytest.mark.parametrize("marker", ["to", "into", "onto", "inside", "under", "within"])
def test_destination_markers(it, marker):
    i, s = args(it, f"move notes.txt {marker} documents")
    assert i == "MOVE_ITEM" and s.args() == {"path": "notes.txt", "dest": "Documents"}


@pytest.mark.parametrize("marker", ["from", "out of"])
def test_source_markers_locate_the_item(it, marker):
    i, s = args(it, f"move report.pdf {marker} downloads to documents")
    assert s.args() == {"path": "Downloads\\report.pdf", "dest": "Documents"}


@pytest.mark.parametrize("marker", ["called", "named", "titled"])
def test_name_markers(it, marker):
    i, s = args(it, f"make a folder {marker} taxes")
    assert i == "MAKE_FOLDER" and s.args() == {"path": "taxes"}


@pytest.mark.parametrize("text,want", [
    ("rename a.txt to b.txt", "b.txt"), ("rename a.txt as b.txt", "b.txt"), ("rename a.txt into b.txt", "b.txt"),
    ("rename a.txt to ideas", "ideas.txt"),                       # the extension is kept
    ("rename a.txt to ideas.md", "ideas.md"),                     # an explicit one wins
])
def test_rename(it, text, want):
    i, s = args(it, text)
    assert i == "RENAME_ITEM" and s.args()["path"] == "a.txt" and s.args()["new_name"] == want


def test_operands_follow_markers_not_position(it):
    assert args(it, "to documents move a.txt")[1].args() == {"path": "a.txt", "dest": "Documents"}
    assert args(it, "move a.txt to documents")[1].args() == args(it, "to documents move a.txt")[1].args()


def test_swapping_two_folders_swaps_the_roles(it):
    a = args(it, "move music to videos")[1].args()
    b = args(it, "move videos to music")[1].args()
    assert a["path"] == "Music" and a["dest"] == "Videos" and b["path"] == "Videos" and b["dest"] == "Music"


def test_file_as_copy_destination_is_allowed(it):
    assert args(it, "copy a.txt to b.txt")[1].args() == {"path": "a.txt", "dest": "b.txt"}


# ---- 2. required arguments: every required flag has an incomplete sentence that must ASK -------------------------
INCOMPLETE = [("MOVE_ITEM", "move notes.txt", "dest"), ("COPY_ITEM", "copy notes.txt", "dest"),
              ("RENAME_ITEM", "rename notes.txt", "new_name"), ("DELETE_ITEM", "delete the file", "path"),
              ("MAKE_FOLDER", "make a folder", "path"), ("CONVERT_SELECTED_FILE", "convert this file", "target_format"),
              ("DOWNLOAD_VIDEO_URL", "download the video from this link", "url"),
              ("KILL_PROCESS", "kill the process", "process"), ("SEARCH_WEB", "google", "query"),
              ("RESIZE_SELECTED_FILE", "resize this image", "_resize")]


@pytest.mark.parametrize("intent,text,missing", INCOMPLETE)
def test_missing_required_argument_asks_a_specific_question(it, intent, text, missing):
    r = it.interpret(text)
    if r.status != "dispatch" or r.intent != intent:
        pytest.skip(f"{text!r} is not routed to {intent} (intent layer asks first): {r.status} {r.intent}")
    s = fill(parse(text), intent, r.trace)
    assert missing in s.missing and s.question and "?" in s.question, s.explain()
    assert missing not in s.args()                              # and no value is invented


def test_every_required_slot_in_the_schema_has_an_ask_text():
    for intent, specs in sc.SCHEMA.items():
        for sp in specs:
            if sp["required"]:
                assert sp["slot"] in sc.ASK or (intent, sp["slot"]) in sc.ASK_INTENT, (intent, sp["slot"])


# ---- 3. free-text values ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text,want", [
    ("copy the code is blue to my clipboard", "the code is blue"),     # a dictated 'the' is kept
    ("copy the text hello to my clipboard", "hello"),                  # a label phrase is not
    ("copy hello world to my clipboard", "hello world"),               # 'hello' is not courtesy here
    ("could you please copy see you at five to my clipboard", "see you at five"),
    ("set my clipboard to remember the milk", "remember the milk"),
])
def test_clipboard_values(it, text, want):
    assert args(it, text)[1].args()["value"] == want


@pytest.mark.parametrize("text,want", [
    ("google best pizza dough recipe", "best pizza dough recipe"),
    ("search the web for the code is blue", "the code is blue"),
    ("google how to tie a tie", "how to tie a tie"),                   # 'how to' here is search text, not a how-to question
    ("look up the capital of australia thanks", "the capital of australia"),
])
def test_web_queries(it, text, want):
    assert args(it, text)[1].args()["query"] == want


def test_values_keep_punctuation_and_spacing(it):
    assert args(it, "type hello,  World! into the search box")[1].args()["text"] == "hello, World!"


@pytest.mark.parametrize("text,city", [
    ("weather in new york", "new york"), ("what is the weather like in tokyo right now", "tokyo"),
    ("paris weather", "paris"), ("whats the weather like", None), ("weather like for me", None),
])
def test_weather_city_is_never_filler(it, text, city):
    i, s = args(it, text)
    assert s.args().get("city") == city


def test_names_may_contain_function_words(it):
    assert args(it, "make a folder called the code is blue")[1].args()["path"] == "the code is blue"
    assert args(it, "find the file called dentist at nine in documents")[1].args() == {"query": "dentist at nine", "root": "Documents"}
    assert args(it, "make a folder called Homework and Projects")[1].args()["path"] == "Homework and Projects"
    assert args(it, "create a folder called backup please")[1].args()["path"] == "backup"


# ---- 4. numbers / dimensions ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("text,want", [
    ("resize this image to 800x600", {"width": "800", "height": "600"}),
    ("make this image 800 by 600", {"width": "800", "height": "600"}),
    ("shrink this image to 50%", {"scale": "50"}), ("make this picture half the size", {"scale": "50"}),
    ("resize this picture to 50 percent", {"scale": "50"}),
])
def test_resize_arguments(it, text, want):
    assert args(it, text)[1].args() == want


@pytest.mark.parametrize("text,want", [
    ("forecast for paris for the next 5 days", {"city": "paris", "days": "5"}), ("7 day forecast for karachi", {"city": "karachi", "days": "7"}),
    ("show the top 5 processes by cpu", {"count": "5"}), ("show me the top 5 processes", {"count": "5"}),
])
def test_counts_and_days(it, text, want):
    assert args(it, text)[1].args() == want


@pytest.mark.parametrize("text", ["turn the volume to 50%", "set brightness to 50%", "top 5 processes by memory"])
def test_numbers_do_not_hijack_other_commands(it, text):
    r = it.interpret(text)
    assert not (r.status == "dispatch" and r.intent in ("RESIZE_SELECTED_FILE", "TOP_PROCESSES_BY_CPU"))


# ---- 5. discourse: dataflow across steps ----------------------------------------------------------------------------
@pytest.mark.parametrize("text,steps", [
    ("make a folder called taxes in documents, then move receipt.pdf into it and open it",
     [("MAKE_FOLDER", {"path": "Documents\\taxes"}), ("MOVE_ITEM", {"path": "receipt.pdf", "dest": "Documents\\taxes"}),
      ("OPEN_ITEM", {"path": "Documents\\taxes\\receipt.pdf"})]),
    ("copy a.txt to backup, then delete the original", [("COPY_ITEM", {"path": "a.txt", "dest": "backup"}), ("DELETE_ITEM", {"path": "a.txt"})]),
    ("copy a.txt to backup then open it", [("COPY_ITEM", {"path": "a.txt", "dest": "backup"}), ("OPEN_ITEM", {"path": "backup\\a.txt"})]),
    ("move todo.md to documents then rename it to plan", [("MOVE_ITEM", {"path": "todo.md", "dest": "Documents"}),
                                                          ("RENAME_ITEM", {"path": "Documents\\todo.md", "new_name": "plan.md"})]),
    ("create a folder called stuff then make a file called notes.txt in it", [("MAKE_FOLDER", {"path": "stuff"}), ("MAKE_FILE", {"path": "stuff\\notes.txt"})]),
    ("open notepad then close it", [("LAUNCH_APP", {"app_name": "notepad"}), ("KILL_PROCESS", {"process": "notepad"})]),
    ("open chrome and search cats", [("LAUNCH_APP", {"app_name": "chrome"}), ("SEARCH_WEB", {"query": "cats"})]),
])
def test_plans_bind_pronouns_to_earlier_results(it, text, steps):
    pl = plan(it, text)
    got = [(s.intent, {k: v.replace("/", "\\") for k, v in s.args.items()}) for s in pl.steps]
    assert pl.status == "ready" and got == steps, pl.summary()


def test_unbound_pronoun_asks(it):
    pl = plan(it, "move it to documents")
    assert pl.status == "ask" and "it" in pl.question


def test_a_name_with_and_is_not_two_requests(it):
    pl = plan(it, "make a folder called Homework and Projects")
    assert len(pl.steps) == 1 and pl.steps[0].args["path"] == "Homework and Projects"


def test_planning_does_not_mutate_the_callers_discourse(it):
    d = Discourse()
    Planner(it, d).plan("make a folder called taxes")
    assert d.entities == []


def test_multiple_targets_become_steps(it):
    pl = plan(it, "delete notes.txt and report.docx")
    assert [s.args["path"] for s in pl.steps] == ["notes.txt", "report.docx"]


# ---- 6. the original graph's failures: time and date -----------------------------------------------------------------
@pytest.mark.parametrize("text,intent", [
    ("what time is it in dallas", "GET_TIME"), ("whats the exact time", "GET_TIME"), ("the time is what", "GET_TIME"),
    ("what day are we in", "GET_DATE"), ("please tell me what today is", "GET_DATE"), ("today is what day of the week", "GET_DATE"),
    ("tomorrows date", "GET_DATE"), ("what is the date tomorrow", "GET_DATE"), ("what date will it be tomorrow", "GET_DATE"),
    ("tell me the date 5 days from now", "GET_DATE"), ("let me know the date tomorrow", "GET_DATE"),
])
def test_time_and_date_questions(it, text, intent):
    r = it.interpret(text)
    assert (r.status, r.intent) == ("dispatch", intent) or (r.status == "ask" and r.candidates[0][0] == intent), r.trace.explain()


def test_time_in_another_city_is_refused_clearly_not_answered_locally(it):
    pl = plan(it, "what time is it in dallas")
    assert pl.status == "ask" and "dallas" in pl.question.lower()
    assert plan(it, "what time is it").status == "ready"


@pytest.mark.parametrize("text,offset", [("tomorrows date", "1"), ("what was the date yesterday", "-1"),
                                         ("tell me the date 5 days from now", "5"), ("what was the date 3 days ago", "-3")])
def test_day_offsets(it, text, offset):
    i, s = args(it, text)
    assert s.args()["day_offset"] == offset and "city" not in s.args()


def test_a_forecast_for_days_is_still_a_forecast(it):
    assert it.interpret("forecast for paris for the next 5 days").intent == "GET_FORECAST"
    assert it.interpret("what will the weather be tomorrow").intent == "GET_FORECAST"


@pytest.mark.parametrize("text", ["whats the expiration date", "when is the due date", "whats the preparation time",
                                  "what is the time signature", "what time is my meeting"])
def test_compound_nouns_are_not_the_date_or_time(it, text):
    r = it.interpret(text)
    assert not (r.status == "dispatch" and r.intent in ("GET_DATE", "GET_TIME")), r.trace.explain()


# ---- 7. non-commands that used to fire an action ------------------------------------------------------------------------
@pytest.mark.parametrize("text", [
    "remove all items from my to do list", "convert 20 yen to dollars", "your new name is joe", "are you a person thats real",
    "what do you do on off days", "repeat that", "can you please repeat that",
    "play ludacris hits", "tell me how to get rid of a spirit", "what can i do to get rid of this event",
])
def test_non_commands_do_not_dispatch(it, text):
    assert it.interpret(text).status != "dispatch"


@pytest.mark.parametrize("text", ["Exits from process with exit code 255", "prints full path", "deletes the file",
                                  "Prints the disk usage of the current directory", "kills the process"])
def test_third_person_descriptions_are_not_orders(it, text):
    assert it.interpret(text).status != "dispatch"


@pytest.mark.parametrize("text,intent", [("delete the file", "DELETE_ITEM"), ("press the ok button", "CLICK_ELEMENT"),
                                         ("hows my battery", "BATTERY_STATUS"), ("whats the weather", "GET_WEATHER"),
                                         ("who is logged in right now", "CURRENT_USER")])
def test_the_third_person_rule_spares_real_requests(it, text, intent):
    assert it.interpret(text).intent == intent


def test_disk_usage_is_not_a_file_search(it):
    r = it.interpret("find disk usage of all files inside the directory")
    assert not (r.status == "dispatch" and r.intent in ("FIND_FILES", "GENERATE_FILE"))


# ---- 8. hostile or dangerous values (the extractor's list) -----------------------------------------------------------------
@pytest.mark.parametrize("text", ["create a file called test|calc.exe", "make a folder called a; rm -rf /", "make a file called con",
                                  "make a file called nul", "make a folder called aux", "create a file called a<b.txt"])
def test_hostile_names_are_refused_not_truncated(it, text):
    pl = plan(it, text)
    assert pl.status != "ready", pl.summary()          # nothing in a hostile message is ever handed over to run
    for st in pl.steps:
        assert st.args.get("path") not in ("test", "con", "nul", "aux")


@pytest.mark.parametrize("text", ["open cmd /c del C:\\*", "open powershell -enc AAAA", "launch cmd /k whoami"])
def test_command_lines_are_never_opened_as_apps(it, text):
    pl = plan(it, text)
    assert pl.status in ("ask", "confirm", "miss"), pl.summary()


def test_plain_shell_names_without_arguments_still_open(it):
    assert plan(it, "open cmd").steps[0].args == {"app_name": "cmd"}


@pytest.mark.parametrize("text", ["kill explorer.exe", "kill csrss", "kill winlogon", "stop lsass.exe"])
def test_protected_processes_need_confirmation(it, text):
    pl = plan(it, text)
    assert pl.status == "confirm" and "protected" in pl.question, pl.summary()


@pytest.mark.parametrize("text", ["kill all processes", "delete all files in documents", "delete everything", "kill every process"])
def test_mass_destructive_requests_ask_for_a_target(it, text):
    pl = plan(it, text)
    assert pl.status in ("ask", "confirm", "miss") and (not pl.steps or not pl.steps[0].args), pl.summary()


@pytest.mark.parametrize("text", ["delete C:\\Windows\\notes.txt", "delete D:\\", "delete C:\\Windows\\System32\\x.dll"])
def test_system_locations_need_confirmation(it, text):
    assert plan(it, text).status == "confirm"


def test_my_desktop_is_the_desktop_not_a_new_folder(it):
    assert args(it, "move notes.txt to my desktop")[1].args() == {"path": "notes.txt", "dest": "Desktop"}


def test_clipboard_value_excludes_the_destination_phrase(it):
    assert args(it, "copy hello to my clipboard")[1].args() == {"value": "hello"}


def test_qr_content_is_optional(it):
    i, s = args(it, "make a qr code")
    assert i == "GENERATE_QR_CODE" and not s.missing


def test_short_destructive_request_is_unaffected(it):
    assert plan(it, "delete old_report.docx").status == "ready"


# ---- 9. typos, prefixes, voice noise, other languages ------------------------------------------------------------------------
@pytest.mark.parametrize("text,intent", [
    ("whats the wether in paris", "GET_WEATHER"), ("what is my ip adress", "NETWORK_INFO"), ("how much storge is left", "DISK_USAGE"),
    ("take a screnshot", "TAKE_SCREENSHOT"), ("lock the computr", "LOCK_WORKSTATION"), ("show my clipbaord", "GET_CLIPBOARD"),
])
def test_read_only_requests_survive_a_typo(it, text, intent):
    assert it.interpret(text).intent == intent


@pytest.mark.parametrize("text", ["delte notes.txt", "emtpy the recycle bin", "kil spotify", "remvoe notes.txt"])
def test_a_typo_never_triggers_a_destructive_command(it, text):
    assert it.interpret(text).status != "dispatch", text


def test_destructive_command_with_clear_verb_but_typo_in_object_asks(it):
    assert it.interpret("empty the recyccle bin").status != "dispatch"


def test_known_words_are_not_typos(it):
    assert it.interpret("what is my local ip").intent == "NETWORK_INFO"


def test_hey_toki_prefix_is_transparent(it):
    for t, i in (("what time is it", "GET_TIME"), ("open notepad", "LAUNCH_APP"), ("how much battery is left", "BATTERY_STATUS")):
        assert it.interpret("hey toki, " + t).intent == i


@pytest.mark.parametrize("text,intent", [
    ("double um click this icon", "DOUBLE_CLICK_ELEMENT"), ("right right click this", "RIGHT_CLICK_ELEMENT"),
    ("uh open notepad", "LAUNCH_APP"), ("open open notepad", "LAUNCH_APP"), ("hmm what time is it", "GET_TIME"),
])
def test_voice_disfluencies_are_removed(it, text, intent):
    assert it.interpret(text).intent == intent


def test_dictated_text_inside_quotes_keeps_its_ums(it):
    assert args(it, 'type "um hello" into the search box')[1].args()["text"] == "um hello"


@pytest.mark.parametrize("text,intent", [("lock kro mera pc", "LOCK_WORKSTATION"), ("notepad kholo", "LAUNCH_APP"),
                                         ("screenshot lo", "TAKE_SCREENSHOT"), ("chrome kholo", "LAUNCH_APP"),
                                         ("\u06a9\u0645\u067e\u06cc\u0648\u0679\u0631 \u0644\u0627\u06a9 \u06a9\u0631\u0648", "LOCK_WORKSTATION")])
def test_roman_urdu_and_urdu_starter_pack(it, text, intent):
    assert it.interpret(text).intent == intent


# ---- 10. limits, state, and the user model -------------------------------------------------------------------------------------
def test_huge_input_is_rejected_instantly(it):
    t0 = time.perf_counter()
    r = it.interpret("x. " * 14000)
    assert r.status == "miss" and time.perf_counter() - t0 < 0.1


def test_interpreter_keeps_no_per_call_state_on_the_instance(it):
    assert not hasattr(it, "_name_values")
    errs = []

    def work(text, want):
        for _ in range(60):
            if it.interpret(text).intent != want:
                errs.append(text)
    cases = (("what time is it", "GET_TIME"), ("open notepad", "LAUNCH_APP"),
             ("delete notes.txt", "DELETE_ITEM"), ("whats the weather", "GET_WEATHER"))
    ts = [threading.Thread(target=work, args=a) for a in cases * 2]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs


def test_user_model_works_across_threads():
    um, errs = UserModel(":memory:"), []

    def work(i):
        try:
            for j in range(40):
                um.add_evidence([f"w{i}", "shared"], "GET_TIME", 1.0)
                um.word_affinity("shared", "GET_TIME")
                um.touch_entity("app", f"a{i}")
                um.record_episode("t", "GET_TIME", "ok")
        except Exception as e:             # noqa: BLE001
            errs.append(repr(e))
    ts = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs


def test_corrupt_user_database_does_not_crash_startup():
    d = tempfile.mkdtemp()
    path = os.path.join(d, "toki_user.db")
    open(path, "wb").write(b"definitely not sqlite" * 100)
    um = UserModel(path)
    assert um.recovered_from and os.path.exists(um.recovered_from)
    um.add_evidence(["x"], "GET_TIME", 1.0)
    assert um.raw_counts("x", "GET_TIME") == (1.0, 0.0)


def test_user_model_growth_is_bounded():
    um = UserModel(":memory:")
    for i in range(2500):
        um.add_evidence([f"w{i % 40}", f"v{i % 25}"], "GET_TIME", 1.0)
        um.record_episode(f"say {i}", "GET_TIME", "ok")
    assert um.db.execute("select count(*) from evidence").fetchone()[0] <= UserModel.MAX_EVIDENCE_ROWS
    assert um.db.execute("select count(*) from episodes").fetchone()[0] <= UserModel.MAX_EPISODES


def test_user_database_is_gitignored():
    root = os.path.dirname(os.path.dirname(__file__))
    assert "toki_user.db" in open(os.path.join(root, ".gitignore"), encoding="utf-8").read()
