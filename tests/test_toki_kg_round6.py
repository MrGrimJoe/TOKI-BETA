"""
Round 6: the pre-wiring fixes (path traversal, dropped clauses, named-file override, mass move, content-edit delete),
the poem.txt decision, taught slang, "how many items", bulk organize confirmation.

Author: MrMIB
"""
import pytest

from toki_kg import Interpreter, Planner, UserModel, build_base_graph


@pytest.fixture(scope="module")
def graph():
    return build_base_graph()


@pytest.fixture()
def planner(graph):
    return Planner(Interpreter(graph, user=UserModel(":memory:")))


def _plan(planner, text):
    return planner.plan(text)


@pytest.mark.parametrize("text", ["make a folder called ../../Windows/System32", "make a folder called ..\\x",
                                  "move a.txt to ..\\backup", "make a file called ../evil.txt"])
def test_parent_traversal_is_refused(planner, text):
    assert _plan(planner, text).status != "ready"


def test_system_location_create_needs_ok(planner):
    assert _plan(planner, "make a folder called C:\\Windows\\foo").status == "confirm"


def test_ordinary_nested_create_is_fine(planner):
    p = _plan(planner, "make a folder called taxes in D:\\Documents")
    assert p.status == "ready" and p.steps[0].args == {"path": "D:\\Documents\\taxes"}


def test_a_named_target_is_never_silently_dropped(planner):
    p = _plan(planner, 'make a folder called "My Stuff" and another called Other')
    assert p.status != "ready"


def test_a_verb_led_tail_is_its_own_step(planner):
    p = _plan(planner, "open notepad and kill it")
    assert [s.intent for s in p.steps] == ["LAUNCH_APP", "KILL_PROCESS"]
    assert p.steps[1].args == {"process": "notepad"}


@pytest.mark.parametrize("text,intent,path", [("resize photo.jpg to 800x600", "RESIZE_SELECTED_FILE", "photo.jpg"),
                                              ("convert photo.png to jpg", "CONVERT_SELECTED_FILE", "photo.png"),
                                              ("compress report.pdf", "COMPRESS_SELECTED_FILE", "report.pdf")])
def test_a_named_file_overrides_the_selection(planner, text, intent, path):
    p = _plan(planner, text)
    assert p.status == "ready" and p.steps[0].intent == intent and p.steps[0].args["path"] == path


def test_without_a_named_file_the_selection_is_used(planner):
    p = _plan(planner, "resize it to 50%")
    assert p.status == "ready" and "path" not in p.steps[0].args


@pytest.mark.parametrize("text", ["move all files to X", "move every file in downloads to backup"])
def test_mass_move_is_not_ready(planner, text):
    assert _plan(planner, text).status != "ready"


@pytest.mark.parametrize("text", ["delete line 2 in file notes.txt", "delete the first paragraph of report.docx"])
def test_deleting_content_is_never_read_as_deleting_the_file(planner, text):
    assert _plan(planner, text).status != "ready"


@pytest.mark.parametrize("text", ["delete notes.txt", "delete the text file called a.txt"])
def test_ordinary_deletes_still_work(planner, text):
    assert _plan(planner, text).status == "ready"


def test_bulk_organize_without_a_folder_needs_ok(planner):
    assert _plan(planner, "organize by file type").status == "confirm"
    assert _plan(planner, "organize downloads by file type").status == "ready"


def test_how_many_items_counts_files_and_folders(planner):
    p = _plan(planner, "how many items are in documents")
    assert p.status == "ready" and [s.intent for s in p.steps] == ["COUNT_FILES", "COUNT_FOLDERS"]


# ---- taught slang -------------------------------------------------------------------------------------------
def test_taught_word_is_used_afterwards(planner):
    assert _plan(planner, "when I say zibble I mean open the file notes.txt").status == "teach"
    p = _plan(planner, "zibble")
    assert p.steps[0].intent == "OPEN_ITEM" or p.status in ("ask", "ready")
    assert planner.it.taught_slang() == {"zibble": "open the file notes.txt"}


def test_taught_word_for_a_destructive_command_always_confirms(planner):
    assert _plan(planner, "when I say gronk I mean delete").status == "teach"
    p = _plan(planner, "gronk notes.txt")
    assert p.status == "confirm" and p.steps[0].intent == "DELETE_ITEM"


@pytest.mark.parametrize("text", ["when I say delete I mean open", "when I say zibble I mean fly to the moon",
                                  "when I say loop I mean loop"])
def test_bad_lessons_are_refused(planner, text):
    assert _plan(planner, text).status == "miss"


def test_taught_word_inside_a_file_name_is_left_alone(planner):
    _plan(planner, "when I say gronk I mean open")
    p = _plan(planner, "open gronk.txt")
    assert p.steps[0].args == {"path": "gronk.txt"}


def test_forget(planner):
    _plan(planner, "when I say gronk I mean open")
    assert planner.it.forget("gronk") and planner.it.taught_slang() == {}


def test_lessons_survive_in_the_user_model(graph, tmp_path):
    db = str(tmp_path / "u.db")
    Planner(Interpreter(graph, user=UserModel(db))).plan("when I say gronk I mean open")
    again = Interpreter(graph, user=UserModel(db))
    assert again.taught_slang() == {"gronk": "open"}


# ---- poem fallback names the file after the request --------------------------------------------------------
@pytest.mark.parametrize("text,name", [
    ("write me a poem", "poem.txt"), ("write a poem called ocean", "ocean.txt"),
    ("write a story called the lighthouse keeper", "the lighthouse keeper.txt"),
    ("write a poem called ode.txt", "ode.txt"), ("write a python script called backup", "backup.py"),
    ("write a poem about the sea", "poem.txt"), ("write a poem called ../../evil", "poem.txt"),
    ("write a poem called it", "poem.txt")])
def test_creative_fallback_file_is_named_after_the_request(text, name):
    from toki_kg.plan import empty_file_for_request
    assert empty_file_for_request(text)[0] == name
