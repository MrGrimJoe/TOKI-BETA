"""
test_toki_kg.py -- tests for the knowledge-graph interpreter and personal overlay.

Offline, deterministic, no Kuzu, no Ollama. Author: MrMIB
"""
import pytest

from toki_kg import Interpreter, Session, UserModel, build_base_graph
from toki_kg.eval import blind_set, blind_set2, blind_set3, blind_set4, heldout_set
from toki_kg.eval.run_eval import new_router, score


@pytest.fixture(scope="module")
def graph():
    return build_base_graph()


@pytest.fixture()
def it(graph):
    return Interpreter(graph)


def test_graph_has_every_tier_a_command(graph):
    assert len(graph.of_type("Command")) == 74
    assert graph.stats()["edges"]["EVOKES"] > 300


@pytest.mark.parametrize("text,intent", [
    ("make a folder called test", None),   # slot-bearing; just must not crash / mis-route
    ("lock my pc", "LOCK_WORKSTATION"),
    ("what's the weather", "GET_WEATHER"),
    ("empty the recycle bin", "EMPTY_RECYCLE_BIN"),
    ("make it louder", "VOLUME_UP"),
    ("increase my volume", "VOLUME_UP"),
    ("check my system temperatures", "TEMPERATURE_SENSORS"),
    ("terminate chrome", "KILL_PROCESS"),
    ("is notepad running", "FIND_PROCESS"),
    ("start chrome for me", "LAUNCH_APP"),
    ("what's on my clipboard", "GET_CLIPBOARD"),
    ("read the qr code in this image", "SCAN_QR_CODE"),
])
def test_known_good_routes(it, text, intent):
    r = it.interpret(text)
    if intent is None:
        assert r.intent in (None, "MAKE_FOLDER")
    else:
        assert (r.status, r.intent) == ("dispatch", intent), r.trace.explain()


@pytest.mark.parametrize("text", [
    "lock the door", "make me a sandwich", "kill the lights", "go to the store",
    "the file was very large", "open up about your feelings", "what time does the store close",
])
def test_structure_rejects_non_commands(it, text):
    assert it.interpret(text).status != "dispatch", it.interpret(text).trace.explain()


def test_negated_action_never_dispatches(it):
    r = it.interpret("dont delete this file")
    assert r.status == "miss" and "negated" in r.trace.reason


def test_verb_noun_sense(it):
    assert it.interpret("duplicate this file").intent == "COPY_ITEM"
    assert it.interpret("find duplicate files").intent == "FIND_DUPLICATE_FILES"


def test_default_reasoning_temperature_means_weather_unless_hardware(it):
    assert it.interpret("is it hot right now").candidates[0][0] == "GET_WEATHER"
    assert it.interpret("how hot is my cpu").candidates[0][0] == "TEMPERATURE_SENSORS"


def test_trace_explains_the_decision(it):
    text = it.interpret("lock my pc").trace.explain()
    assert "LOCK_WORKSTATION" in text and "frame" in text


def test_router_result_contract(it):
    assert it.interpret("lock my pc").as_router_result() == {"intent": "LOCK_WORKSTATION"}
    assert it.interpret("tell me a joke").as_router_result() is None
    ask = it.interpret("is it hot right now").as_router_result()
    assert "ask" in ask


# ---- personal overlay ---------------------------------------------------

def test_learns_from_two_confirmations_not_one(graph):
    user = UserModel()
    it = Interpreter(graph, user=user)
    q = "is it hot right now"
    first = it.interpret(q)
    assert first.status == "ask"
    it.learn(first, "GET_WEATHER", "confirmed")
    assert it.interpret(q).status == "ask"            # one signal is not enough
    it.learn(it.interpret(q), "GET_WEATHER", "confirmed")
    assert it.interpret(q).status == "dispatch"       # two is
    assert "hot" in user.summary() or "GET_WEATHER" in user.summary()


def test_rejection_pulls_a_command_back(graph):
    user = UserModel()
    it = Interpreter(graph, user=user)
    q = "is it hot right now"
    for _ in range(2):
        it.learn(it.interpret(q), "GET_WEATHER", "confirmed")
    assert it.interpret(q).status == "dispatch"
    for _ in range(3):
        it.learn(it.interpret(q), "GET_WEATHER", "rejected")
    assert it.interpret(q).status == "ask"


def test_overlay_never_promotes_risky_commands(graph):
    user = UserModel()
    it = Interpreter(graph, user=user)
    for _ in range(10):
        user.add_evidence(["trash", "folder"], "DELETE_ITEM", 1.0)
    r = it.interpret("trash this folder")
    delete = next(c for c in r.trace.candidates if c.intent == "DELETE_ITEM")
    assert delete.user == 0.0
    # and a modify-effect tie (organize by topic vs by type) stays a question
    for _ in range(10):
        user.add_evidence(["organize", "topic"], "ORGANIZE_FILES_BY_TOPIC", 1.0)
    assert it.interpret("organize this folder by topic").status == "ask"


def test_overlay_cannot_override_a_veto(graph):
    user = UserModel()
    it = Interpreter(graph, user=user)
    for _ in range(10):
        user.add_evidence(["clipboard", "whats"], "SET_CLIPBOARD", 1.0)
    # GET_CLIPBOARD is not vetoed by the overlay, and SET_CLIPBOARD gains nothing risky
    assert it.interpret("whats on my clipboard").intent == "GET_CLIPBOARD"


def test_unknown_app_is_asked_once_then_learned(graph):
    user = UserModel()
    it = Interpreter(graph, user=user)
    r = it.interpret("open fooapp")
    assert r.status == "ask" and "fooapp" in r.question
    it.learn(r, "LAUNCH_APP", "confirmed")
    assert it.interpret("open fooapp").intent == "LAUNCH_APP"


def test_time_decay_forgets_old_habits():
    now = [1_000_000.0]
    user = UserModel(clock=lambda: now[0], half_life_days=30)
    user.add_evidence(["hot"], "GET_WEATHER", 1.0)
    user.add_evidence(["hot"], "GET_WEATHER", 1.0)
    fresh = user.word_affinity("hot", "GET_WEATHER")
    now[0] += 90 * 86400
    assert user.word_affinity("hot", "GET_WEATHER") < fresh / 4


def test_overlay_is_inspectable_and_erasable(graph):
    user = UserModel()
    it = Interpreter(graph, user=user)
    for _ in range(3):
        it.learn(it.interpret("is it hot right now"), "GET_WEATHER", "confirmed")
    assert "GET_WEATHER" in user.summary()
    assert user.export()["evidence"]
    user.reset()
    assert "(nothing yet)" in user.summary()


def test_session_resolves_it_to_recent_entity():
    now = [0.0]
    s = Session(clock=lambda: now[0], max_age_s=60)
    s.touch("path", r"D:\Homework")
    assert s.resolve("path") == r"D:\Homework"
    now[0] = 120
    assert s.resolve("path") is None


# ---- quality guards (not tuning targets) -----------------------------------

def test_quality_guard_frozen_sets(graph):
    """Regression floor, not a tuning target. A wrong dispatch is the failure that matters."""
    fn = new_router(Interpreter(graph))
    # floors sit a couple of points under the current score so a real regression fails but noise does not
    for ds, min_correct, max_false in ((heldout_set, 69, 0), (blind_set, 56, 0), (blind_set2, 56, 0),
                                       (blind_set3, 47, 0), (blind_set4, 76, 0)):
        c, nfp, _ = score(fn, ds.POSITIVES, ds.NEGATIVES)
        assert c["correct"] >= min_correct, (ds.__name__, c)
        assert c["WRONG"] == 0, (ds.__name__, "wrong dispatch")
        assert len(nfp) <= max_false, (ds.__name__, nfp)


def test_statements_and_howtos_do_not_run(it):
    assert it.interpret("i just copied my homework from a friend").status == "miss"
    r = it.interpret("how do i delete a file in python")
    assert r.status == "ask" and "how-to" in r.question
    assert it.interpret("what does the word volume mean").status != "dispatch"


def test_bare_move_needs_an_object(it):
    assert it.interpret("move over please").status != "dispatch"
    assert it.interpret("move song.mp3 to music").intent == "MOVE_ITEM"


# ---- round-four rules: each one with the near-misses that must NOT trigger it ----------

def _dispatches(it, text, intent):
    r = it.interpret(text)
    assert (r.status, r.intent) == ("dispatch", intent), r.trace.explain()


def _not_dispatching(it, text):
    r = it.interpret(text)
    assert r.status != "dispatch", r.trace.explain()


@pytest.mark.parametrize("text,intent", [
    ("what is in my music folder", "LIST_FILES"),       # multi-word alias must not demote itself
    ("what is on my desktop", "LIST_FILES"),
    ("where is notes.txt", "FIND_FILES"),
    ("where did i save budget.xlsx", "FIND_FILES"),
    ("when was notes.txt last modified", "ITEM_PROPERTIES"),
])
def test_wh_questions_carry_an_implied_action(it, text, intent):
    _dispatches(it, text, intent)


@pytest.mark.parametrize("text", ["where is my mouse", "what is on tv tonight", "when was the moon landing"])
def test_wh_questions_without_a_file_do_not_dispatch(it, text):
    _not_dispatching(it, text)


def test_when_was_x_created_is_a_question_not_a_create(it):
    """Used to dispatch MAKE_FILE, i.e. it would have created the file it was asked about."""
    r = it.interpret("when was notes.txt created")
    assert r.intent != "MAKE_FILE" and r.status != "dispatch"


@pytest.mark.parametrize("text,intent", [
    ("i need an empty file named todo.txt", "MAKE_FILE"),
    ("start a blank text document", "MAKE_FILE"),
    ("i want an empty folder named stuff", "MAKE_FOLDER"),
    ("i want to start a fresh text file", "MAKE_FILE"),
])
def test_indefinite_new_means_create(it, text, intent):
    _dispatches(it, text, intent)


@pytest.mark.parametrize("text", [
    "show me a new file", "find a blank file", "a blank wall", "i need a blank check",
    "what is a new folder", "delete a new file",
])
def test_indefinite_new_does_not_overreach(it, text):
    r = it.interpret(text)
    assert not (r.status == "dispatch" and r.intent in ("MAKE_FILE", "MAKE_FOLDER")), r.trace.explain()


def test_existence_questions_do_not_create(it):
    r = it.interpret("is there a new folder")
    assert r.intent not in ("MAKE_FOLDER", "MAKE_FILE"), r.trace.explain()
    assert it.interpret("is there an empty folder in documents").intent != "MAKE_FOLDER"


@pytest.mark.parametrize("text", [
    "what is a hostname", "whats an ip address", "what does uptime mean", "define uptime",
    "what is the meaning of life", "what is a process",
])
def test_definitional_questions_are_answered_not_run(it, text):
    r = it.interpret(text)
    assert r.status == "miss" and "explanation" in r.trace.reason, r.trace.explain()


@pytest.mark.parametrize("text,intent", [
    ("what is the time", "GET_TIME"), ("what is my ip address", "NETWORK_INFO"),
    ("what is the current username", "CURRENT_USER"),
])
def test_definitional_guard_spares_real_questions(it, text, intent):
    _dispatches(it, text, intent)


@pytest.mark.parametrize("text,intent", [
    ("where am i", "GET_LOCATION"),
    ("where am i right now", "GET_LOCATION"),
    ("where am i in the world", "GET_LOCATION"),
    ("where am i in the file system", "CURRENT_LOCATION"),
    ("what folder am i in", "CURRENT_LOCATION"),
])
def test_where_am_i_is_geographic_unless_a_filesystem_word_is_present(it, text, intent):
    _dispatches(it, text, intent)


@pytest.mark.parametrize("text,intent", [
    ("list every running process", "PROCESS_LIST"),
    ("list running processes", "PROCESS_LIST"),
    ("kill the running process", "KILL_PROCESS"),
    ("show installed apps", "LIST_INSTALLED_APPS"),
    ("open this file", "OPEN_ITEM"),                    # "open" is a verb, never an adjective
    ("open report.docx", "OPEN_ITEM"),
])
def test_adjectival_participles_are_not_commands(it, text, intent):
    _dispatches(it, text, intent)


@pytest.mark.parametrize("text,intent", [
    ("put all the pdfs in a folder named papers", "GROUP_FILES_BY_EXTENSION"),
    ("put the jpgs in a folder named pics", "GROUP_FILES_BY_EXTENSION"),
    ("convert this png to jpg", "CONVERT_SELECTED_FILE"),     # singular still means convert
])
def test_plural_format_is_a_group_singular_is_a_conversion(it, text, intent):
    _dispatches(it, text, intent)


@pytest.mark.parametrize("text,intent", [
    ("list everything in downloads", "LIST_FILES"),
    ("show downloads", "LIST_FILES"),
    ("what is in my downloads", "LIST_FILES"),     # used to dispatch DOWNLOAD_PLAYING_VIDEO
    ("download this video", "DOWNLOAD_PLAYING_VIDEO"),
    ("look for duplicates in downloads", "FIND_DUPLICATE_FILES"),
])
def test_downloads_noun_versus_verb(it, text, intent):
    _dispatches(it, text, intent)


@pytest.mark.parametrize("text,intent", [
    ("put hello there on my clipboard", "SET_CLIPBOARD"),
    ("place the word cat on my clipboard", "SET_CLIPBOARD"),
    ("put my clipboard in a file", "SAVE_CLIPBOARD_TO_FILE"),
    ("what is on my clipboard", "GET_CLIPBOARD"),
])
def test_clipboard_setter_verbs(it, text, intent):
    _dispatches(it, text, intent)


def test_clipboard_to_a_folder_is_not_a_plain_set(it):
    assert it.interpret("put my clipboard on my desktop").intent != "SET_CLIPBOARD" or \
        it.interpret("put my clipboard on my desktop").status != "dispatch"


@pytest.mark.parametrize("text,intent", [
    ("look up python tutorials", "SEARCH_WEB"),
    ("look up the capital of australia", "SEARCH_WEB"),
    ("look up report.pdf", "FIND_FILES"),                       # a named file stays a file search
    ("find out the weather", "GET_WEATHER"),                    # dedicated commands win
])
def test_look_up_is_a_web_search_unless_something_better_fits(it, text, intent):
    _dispatches(it, text, intent)


def test_look_up_the_weather_stays_with_the_weather_command(it):
    assert it.interpret("look up the weather in paris").candidates[0][0] == "GET_WEATHER"


@pytest.mark.parametrize("text,intent", [
    ("mute my computer", "TOGGLE_MUTE"), ("silence my computer", "TOGGLE_MUTE"),
    ("make my computer quieter", "VOLUME_DOWN"), ("turn up my pc volume", "VOLUME_UP"),
    ("unzip the selected archive", "EXTRACT_SELECTED_FILE"),
    ("make this picture half the size", "RESIZE_SELECTED_FILE"),
    ("show my available printers", "LIST_PRINTERS"),
    ("how warm is my cpu", "TEMPERATURE_SENSORS"),
    ("what is the name of this pc", "HOSTNAME"),
    ("break this file path down", "SPLIT_PATH"),
])
def test_scope_words_descriptors_and_vetoes(it, text, intent):
    _dispatches(it, text, intent)


@pytest.mark.parametrize("text,intent", [
    ("write a python script that renames files", "GENERATE_FILE"),
    ("write a poem and save it to a file", "GENERATE_FILE"),
    ("write some code for this", "GENERATE_FILE"),
    ("write a program that sorts numbers", "GENERATE_FILE"),
    ("make me a python script", "GENERATE_FILE"),
    ("make me a calculator program", "GENERATE_FILE"),         # GENERATE_FILE's own phrasing; was FIND_PROCESS
])
def test_generate_file_needs_something_file_like(it, text, intent):
    _dispatches(it, text, intent)


@pytest.mark.parametrize("text,file", [("write me a poem about love", "poem.txt"), ("write me a story", "story.txt"),
                                      ("write a poem about the sea", "poem.txt"), ("write me a haiku", "poem.txt")])
def test_creative_write_makes_an_empty_named_file_and_says_it_cannot_generate(it, text, file):
    """Decision: no generator yet, so 'write me a poem' creates poem.txt and tells the person why it is empty."""
    from toki_kg import Planner
    p = Planner(it).plan(text)
    assert p.status == "ready", p.summary()
    assert [s.intent for s in p.steps] == ["MAKE_FILE"] and p.steps[0].args == {"path": file}
    assert "can't generate" in p.notices[0]


def test_named_file_in_a_generate_request_is_kept(it):
    from toki_kg import Planner
    p = Planner(it).plan("write a poem called ode.txt")
    assert p.steps[0].args == {"path": "ode.txt"}


def test_calculator_program_is_never_a_process_lookup(it):
    r = it.interpret("make me a calculator program")
    cand = next(c for c in r.trace.candidates if c.intent == "FIND_PROCESS")
    assert cand.veto, "FIND_PROCESS must be vetoed by a create/generate verb"
