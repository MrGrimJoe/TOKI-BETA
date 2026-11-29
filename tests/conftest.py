import sys
from pathlib import Path

import pytest

# Make the project root importable regardless of where pytest is invoked from.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import extractor


@pytest.fixture(autouse=True)
def _reset_file_index_between_tests():
    """extractor.file_index is a module-level singleton that scans once and
    caches forever (by design -- see its own docstring -- so production
    doesn't rescan the real disk every turn). That's a real test-isolation
    hazard: whichever test happens to trigger its first scan wins for the
    rest of the pytest process, including tests using their own
    monkeypatched sandbox roots. Confirmed directly: a real end-to-end
    pipeline test exercising resolve_open_target() against the real
    (non-Windows) environment permanently cached an empty entry list,
    silently starving test_file_index.py's sandbox-based tests of ever
    seeing their own tmp_path files if that pipeline test ran first.
    Resetting to a fresh, unscanned FileIndex before every test removes
    the ordering dependency entirely."""
    extractor.file_index = extractor.FileIndex()
    yield
    extractor.file_index = extractor.FileIndex()


@pytest.fixture(autouse=True)
def _generation_env(request, monkeypatch):
    """Content generation is OFF by default (a "write me a poem" request makes an empty poem.txt and says it can't
    generate yet -- see toki_kg/ontology_extension.generation_available). The older tests exercise the generator
    path itself, so they run with it on; the toki_kg tests run with the shipped default."""
    if request.node.fspath.basename.startswith("test_toki_kg"):
        monkeypatch.delenv("TOKI_GENERATION", raising=False)
    else:
        monkeypatch.setenv("TOKI_GENERATION", "1")


# Running the suite rewrites four TRACKED data files (the app's own memory/log files and the Kuzu graph the
# orchestrator tests open). A second run on top of the mutated copies produced dozens of bogus errors, and the
# files then showed up as local changes. Snapshot them when the session STARTS and put them back when it ENDS.
# (Session hooks, not a fixture: tests skipped by a marker never reach a fixture, but their skip records are still
# appended to execution_test_log.jsonl, so a fixture's snapshot would already contain them.)
# Opt out with TOKI_TEST_KEEP_DATA=1 (e.g. when you WANT the logs the run wrote). If you use the app at the same
# time as the tests, entries it writes during the run are rolled back too -- run them separately.
_TRACKED_DATA = ("toki_graph_db", "conversation_memory.jsonl", "execution_test_log.jsonl", "vocab_staging.jsonl")
_data_snapshot = {"dir": None, "names": []}


def pytest_sessionstart(session):
    import os
    import shutil
    import tempfile

    if os.environ.get("TOKI_TEST_KEEP_DATA") == "1":
        return
    root = Path(__file__).resolve().parent.parent
    tmp = Path(tempfile.mkdtemp(prefix="toki-test-data-"))
    names = []
    for name in _TRACKED_DATA:
        src = root / name
        try:
            if src.is_dir():
                shutil.copytree(src, tmp / name)
                names.append(name)
            elif src.is_file():
                shutil.copy2(src, tmp / name)
                names.append(name)
        except OSError:
            pass
    _data_snapshot["dir"], _data_snapshot["names"] = tmp, names


def pytest_sessionfinish(session, exitstatus):
    import shutil

    tmp = _data_snapshot["dir"]
    if tmp is None:
        return
    root = Path(__file__).resolve().parent.parent
    for name in _data_snapshot["names"]:
        dst, src = root / name, tmp / name
        try:
            if src.is_dir():
                shutil.rmtree(dst, ignore_errors=True)
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)
        except OSError:
            pass          # e.g. a file still held open on Windows: leave it, never fail the run for this
    shutil.rmtree(tmp, ignore_errors=True)
    _data_snapshot["dir"] = None
