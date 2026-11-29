"""
bridge.py: modes, fail-open behaviour, shadow log. Author: MrMIB
"""
import json

import pytest

from toki_kg.bridge import KgFirstRouter, KgRouter, NullRouter, ShadowRouter, make_router, make_wcl_resolver


class Legacy:
    def __init__(self):
        self.closed = False

    def classify(self, t):
        return {"intent": "OPEN_ITEM"} if t.startswith("open") else None

    def classify_or_ask(self, t):
        return self.classify(t) or {"ask": "?", "unknown_words": []}

    def close(self):
        self.closed = True


def test_legacy_mode_returns_the_old_router_untouched():
    old = Legacy()
    assert make_router(old, mode="legacy") is old


def test_shadow_returns_the_old_answer_and_logs_disagreements(tmp_path):
    log = tmp_path / "log.jsonl"
    r = make_router(Legacy(), mode="shadow", user_db=":memory:", log_path=str(log))
    assert isinstance(r, ShadowRouter)
    assert r.classify("delete notes.txt") is None            # the old answer, unchanged
    assert r.classify("open notes.txt") == {"intent": "OPEN_ITEM"}
    rows = [json.loads(x) for x in log.read_text().splitlines()]
    assert len(rows) == 1 and rows[0]["old"] is None and rows[0]["new"] == "DELETE_ITEM"


def test_shadow_never_raises_when_kg_breaks(tmp_path):
    class Broken:
        def classify(self, t):
            raise RuntimeError("boom")
        classify_or_ask = classify
    r = ShadowRouter(Legacy(), Broken(), str(tmp_path / "x.jsonl"))
    assert r.classify("open a") == {"intent": "OPEN_ITEM"}
    assert r.classify_or_ask("open a") == {"intent": "OPEN_ITEM"}


def test_kg_mode_uses_kg_then_falls_back():
    r = make_router(Legacy(), mode="kg", user_db=":memory:")
    assert isinstance(r, KgFirstRouter)
    assert r.classify("what time is it") == {"intent": "GET_TIME"}
    assert "ask" in r.classify_or_ask("zzz qqq")


def test_kg_mode_works_without_a_legacy_router():
    r = make_router(None, mode="kg", user_db=":memory:")
    assert r.classify("what time is it") == {"intent": "GET_TIME"}
    assert isinstance(r.legacy, NullRouter)


def test_unknown_intents_are_not_dispatched():
    k = KgRouter(known_intents={"GET_DATE"})
    assert k.classify("what time is it") is None


def test_bad_mode_falls_back_to_legacy():
    old = Legacy()
    assert make_router(old, mode="nonsense") is old


def test_close_reaches_the_old_router():
    old = Legacy()
    make_router(old, mode="kg", user_db=":memory:").close()
    assert old.closed


def test_default_mode_is_kg(monkeypatch):
    """The app talks to toki_kg unless TOKI_ROUTER says otherwise."""
    monkeypatch.delenv("TOKI_ROUTER", raising=False)
    monkeypatch.delenv("TOKI_WCL", raising=False)
    old = Legacy()
    assert isinstance(make_router(old, user_db=":memory:"), KgFirstRouter)
    from toki_kg.bridge import WclKgFirst

    class Kuzu:
        conn = object()
        def resolve(self, q):
            return {"status": "UNRESOLVED", "tier": None, "loose_candidates": []}
        def close(self):
            pass
    assert isinstance(make_wcl_resolver(Kuzu()), WclKgFirst)


def test_wrappers_hand_unknown_attributes_to_the_router_they_wrap():
    old = Legacy()
    old.db = "the-database"
    for r in (make_router(old, mode="kg", user_db=":memory:"), make_router(old, mode="shadow", user_db=":memory:")):
        assert r.db == "the-database"
