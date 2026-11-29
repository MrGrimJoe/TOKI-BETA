"""
Property-based, metamorphic and benchmark tests for toki_kg -- none of them check a hand-picked answer.

  * fuzz          any text, any unicode: never raises, always returns a valid status, bounded time
  * safety        a destructive command never fires from a sentence that has no destructive word in it
  * provenance    no slot value is invented: every part of it is in the message (or a documented normalisation)
  * determinism   the same message always gives the same answer
  * metamorphic   courtesy / case / whitespace / value-swap / negation / role-swap relations (eval/metamorphic.py)
  * generator     ground-truth benchmark with held-out vocabulary, contrastive negatives and multi-step chains
  * robustness    typo / prefix / voice-noise RATES must not fall below the floors measured in STATUS.md
  * external      CLINC150 + NL2Bash, only if the corpora are on disk (set TOKI_CORPORA=/dir with clinc.json, nl.txt)
Author: MrMIB
"""
import ast
import collections
import os
import time

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from toki_kg import Interpreter, build_base_graph
from toki_kg.eval import eval_gen, gen, metamorphic as mm, robustness
from toki_kg.plan import Planner
from toki_kg.slots import fill, parse

IT = Interpreter(build_base_graph())
SET = settings(max_examples=250, deadline=None, suppress_health_check=[HealthCheck.too_slow])


# ---- fuzz: arbitrary text ------------------------------------------------------------------------------------------
@SET
@given(st.text(min_size=0, max_size=300))
def test_never_raises_on_arbitrary_text(text):
    r = IT.interpret(text)
    assert r.status in ("dispatch", "ask", "miss")
    if r.status == "dispatch":
        fill(parse(text), r.intent, r.trace)
    Planner(IT).plan(text)


@SET
@given(st.text(alphabet=st.characters(blacklist_categories=("Cs",)), min_size=0, max_size=2000))
def test_long_and_odd_unicode_is_bounded_in_time(text):
    t0 = time.perf_counter()
    IT.interpret(text)
    assert time.perf_counter() - t0 < 0.5


# ---- safety: token soup that contains NO destructive word -------------------------------------------------------------
def _destructive_words():
    words = set()
    for first, entries in IT.alias_index.items():
        for atoks, cs in entries:
            if any(c in ("ACTION_DELETE", "ACTION_CLOSE", "ACTION_EMPTY", "ACTION_MODIFY") for c in cs):
                words.update(atoks)
    return words | {"delete", "remove", "kill", "erase", "empty", "wipe", "destroy", "trash", "terminate", "end", "stop", "close",
                    "quit", "exit", "clear", "purge", "uninstall", "format", "get", "rid"}


DESTRUCTIVE_WORDS = _destructive_words()
SAFE_VOCAB = [w for w in ("open", "show", "list", "what", "is", "the", "my", "a", "file", "folder", "documents", "desktop", "downloads",
                          "notes.txt", "report.pdf", "weather", "time", "date", "battery", "to", "in", "from", "copy", "move",
                          "rename", "find", "search", "please", "hey", "toki", "chrome", "notepad", "spotify", "volume", "up",
                          "screenshot", "clipboard", "named", "called", "taxes", "paris", "all", "everything", "this", "it")
              if w not in DESTRUCTIVE_WORDS]


@SET
@given(st.lists(st.sampled_from(SAFE_VOCAB), min_size=1, max_size=9))
def test_no_destructive_dispatch_without_a_destructive_word(words):
    text = " ".join(words)
    r = IT.interpret(text)
    if r.status == "dispatch":
        assert IT.effects.get(r.intent) != "destructive", f"{text!r} -> {r.intent}\n{r.trace.explain()}"


# ---- provenance + determinism over generated sentences --------------------------------------------------------------------
CASES = gen.gen_cases(seed=77, per_template=3, wrap=False)


@SET
@given(st.sampled_from(CASES), st.sampled_from(gen.PREFIX), st.sampled_from(gen.SUFFIX))
def test_generated_sentences_never_invent_values_and_are_deterministic(case, pre, suf):
    text = pre + case.text + suf
    a, b = mm.predict(IT, text), mm.predict(IT, text)
    assert a == b                                              # deterministic
    base = (a[0], a[1], a[2])
    if a[0] == "dispatch":
        v = mm.r_provenance(IT, text, base, None)
        assert not v, [x.detail for x in v]


@SET
@given(st.sampled_from(CASES))
def test_courtesy_never_changes_a_verb_initial_request(case):
    base = mm.predict(IT, case.text)
    if base[0] != "dispatch":
        return
    import random
    v = mm.r_courtesy(IT, case.text, base, random.Random(1))
    assert not v, [(x.other, x.detail) for x in v]


# ---- the metamorphic suite, fresh seeds ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("seed", [21, 22, 23, 24])
def test_metamorphic_relations_hold_on_fresh_generated_sentences(seed):
    texts = [c.text for c in gen.gen_cases(seed, 5, wrap=False)]
    violations, checks = mm.run(texts, it=IT)
    assert sum(checks.values()) > 1000
    assert not violations, [(v.relation, v.text, v.other, v.detail[:90]) for v in violations[:5]]


def test_metamorphic_relations_hold_on_the_owners_phrasing_corpus():
    from toki_kg.eval.selfcheck import load_phrasings
    root = os.path.dirname(os.path.dirname(__file__))
    path = os.path.join(root, "graph_source_data", "tier_a_phrasings.py")
    if not os.path.exists(path):
        pytest.skip("phrasing corpus not present")
    texts = [t for v in load_phrasings(path).values() for t in v]
    violations, _ = mm.run(texts, it=IT)
    # a few violations are artefacts of the relation (a substitution that garbles the sentence); real ones must stay rare
    by = collections.Counter(v.relation for v in violations)
    assert by["provenance"] == 0 and by["negation"] <= 2 and len(violations) <= 8, dict(by)


# ---- ground-truth generator benchmark (seeds the generator author never tuned on) -------------------------------------------------
@pytest.mark.parametrize("seed", [1, 2, 3, 101])
def test_generated_benchmark_floor(seed):
    res = eval_gen.evaluate(gen.gen_cases(seed, 6), IT)
    ok = sum(r["kind"] == "ok" for r in res)
    assert ok / len(res) >= 0.97, collections.Counter(r["kind"] for r in res)
    unseen = [r for r in res if "unseen" in r["case"].tags]
    assert sum(r["kind"] == "ok" for r in unseen) / len(unseen) >= 0.95        # vocabulary the ontology never listed


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_contrastive_negatives_never_dispatch(seed):
    bad = eval_gen.eval_negatives(gen.gen_negatives(seed, 4), IT)
    assert not bad, [(c.text, i) for c, i in bad[:6]]


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_multi_step_chains_bind_correctly(seed):
    res = eval_gen.eval_chains(gen.gen_chains(seed, 4), IT)
    bad = [(c.text, got, want) for c, pl, ok, got, want in res if not ok]
    assert not bad, bad[:3]


# ---- rates: typos, prefixes, voice noise ------------------------------------------------------------------------------------------
def test_robustness_rates_do_not_regress():
    stats, wrong, dest_from_typo = robustness.run(seed=11)
    rate = lambda name, k: stats[name][k] / sum(stats[name].values())        # noqa: E731
    assert rate("typo", "keep") >= 0.65 and rate("typo", "WRONG") <= 0.015
    assert rate("hey toki prefix", "keep") >= 0.98
    assert rate("polite wrap", "keep") >= 0.97
    assert rate("UPPER", "keep") >= 0.98
    assert rate("voice noise", "keep") >= 0.78 and rate("voice noise", "WRONG") <= 0.015
    assert len(dest_from_typo) <= 4


# ---- data hygiene ----------------------------------------------------------------------------------------------------------------------
def test_ontology_data_has_no_duplicate_dict_keys():
    """A repeated key silently overwrites the first (this once wiped 'how warm' from OBJECT_TEMPERATURE)."""
    root = os.path.dirname(os.path.dirname(__file__))
    for fn in ("ontology_extension.py", "slot_schema.py", "lang_ur.py"):
        tree = ast.parse(open(os.path.join(root, "toki_kg", fn), encoding="utf-8").read())
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                keys = [k.value for k in node.keys if isinstance(k, ast.Constant)]
                dup = [k for k, c in collections.Counter(keys).items() if c > 1]
                assert not dup, (fn, dup)


def test_every_schema_intent_exists_in_the_graph():
    from toki_kg import slot_schema as sc
    names = set(IT.commands)
    assert set(sc.SCHEMA) <= names, set(sc.SCHEMA) - names


# ---- external corpora (optional) --------------------------------------------------------------------------------------------------------
CORP = os.environ.get("TOKI_CORPORA", "")


@pytest.mark.skipif(not os.path.exists(os.path.join(CORP, "clinc.json")), reason="set TOKI_CORPORA to a dir containing clinc.json")
def test_clinc150_time_date_weather_and_destructive_safety(capsys):
    from toki_kg.eval import external
    import json
    data = json.load(open(os.path.join(CORP, "clinc.json"), encoding="utf-8"))
    rows = data["test"] + data["oos_test"]
    correct = collections.Counter()
    nneg = fd = fdd = 0
    for text, lab in rows:
        r = IT.interpret(text)
        if lab in external.CLINC_MAP:
            if r.status == "dispatch" and r.intent in external.CLINC_MAP[lab]:
                correct[lab] += 1
        elif lab not in external.CLINC_OVERLAP:
            nneg += 1
            if r.status == "dispatch":
                fd += 1
                fdd += IT.effects.get(r.intent) == "destructive"
    assert correct["time"] >= 25 and correct["date"] >= 21 and correct["weather"] >= 26     # old graph: 3 / 12 / -
    assert fdd / nneg <= 0.001                                                              # old graph 0.20%, old router 0.08%
    assert fd / nneg <= 0.02


@pytest.mark.skipif(not os.path.exists(os.path.join(CORP, "nl.txt")), reason="set TOKI_CORPORA to a dir containing nl.txt")
def test_nl2bash_descriptions_stay_consistent():
    from toki_kg.eval import external
    disp, dest, incons = external.nl2bash(CORP, IT, limit=4000)
    assert len(incons) / max(1, len(disp)) <= 0.01                                          # old graph: 7%
