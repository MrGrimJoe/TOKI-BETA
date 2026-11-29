"""
run_eval.py -- compares the old TF-IDF GraphRouter with the new knowledge-graph
Interpreter on the same prompts.

Sets
  dev       tests/test_routing_generalization_sweep.py (HIT_EXPECTED + KNOWN_GAPS)
            plus the false-positive misses in tests/test_graph_router.py.
            Used while tuning the one set of global thresholds.
  heldout   toki_kg/eval/heldout_set.py -- written before the engine existed.
  blind     toki_kg/eval/blind_set.py   -- written last, run once.

Outcomes for a positive: correct | asked (right intent in the question) |
asked-wrong | miss | WRONG (dispatched the wrong intent -- the dangerous one).
Outcomes for a negative: ok (miss/ask) | FALSE-DISPATCH.

Author: MrMIB
"""
import importlib.util
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from toki_kg import Interpreter, build_base_graph  # noqa: E402


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, str(path))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def dev_sets():
    sw = _load(ROOT / "tests" / "test_routing_generalization_sweep.py", "sweep")
    pos = [(p, i) for i, p in sw.HIT_EXPECTED] + [(p, i) for p, i, _ in sw.KNOWN_GAPS]
    neg = ["clear the screen", "stop the music", "kill the lights", "remove this annoying popup",
           "go to the store", "hey how's it going", "hey", "hi"]
    return pos, neg


def old_router():
    from graph_router import GraphRouter
    r = GraphRouter()
    def f(text):
        res = r.classify(text)
        return ("dispatch", res["intent"], None) if res else ("miss", None, None)
    return f


def new_router(it):
    def f(text):
        r = it.interpret(text)
        asked = [n for n, _ in r.candidates[:2]] if r.status == "ask" else None
        return (r.status, r.intent, asked)
    return f


def score(fn, pos, neg, verbose=False):
    c = Counter(); bad = []
    for p, want in pos:
        status, got, asked = fn(p)
        if status == "dispatch":
            k = "correct" if got == want else "WRONG"
        elif status == "ask":
            k = "asked" if want in (asked or []) else "asked-wrong"
        else:
            k = "miss"
        c[k] += 1
        if k not in ("correct",):
            bad.append((k, p, want, got or asked))
    nfp = []
    for n in neg:
        status, got, asked = fn(n)
        if status == "dispatch" and got not in (None, "CHAT"):
            nfp.append((n, got))
    return c, nfp, bad


def report(title, pos, neg, old, new, verbose=False):
    print(f"\n=== {title}: {len(pos)} positives, {len(neg)} negatives ===")
    for label, fn in (("old TF-IDF router", old), ("new knowledge graph", new)):
        c, nfp, bad = score(fn, pos, neg)
        n = len(pos)
        print(f"{label:22} correct {c['correct']:3}/{n} ({c['correct']/n:4.0%})  asked(right) {c['asked']:2}  "
              f"asked(wrong) {c['asked-wrong']:2}  miss {c['miss']:2}  WRONG-DISPATCH {c['WRONG']:2}  "
              f"false-dispatch on negatives {len(nfp)}/{len(neg)}")
        if verbose and label.startswith("new"):
            for k, p, want, got in bad:
                print(f"     {k:11} {p!r}  want {want}  got {got}")
            for n_, g_ in nfp:
                print(f"     FALSE-DISPATCH {n_!r} -> {g_}")


if __name__ == "__main__":
    verbose = "-v" in sys.argv
    sets = [a for a in sys.argv[1:] if not a.startswith("-")] or ["dev", "heldout"]
    old = old_router()
    it = Interpreter(build_base_graph())
    new = new_router(it)
    if "dev" in sets:
        p, n = dev_sets(); report("DEV (tuning set)", p, n, old, new, verbose)
    if "heldout" in sets:
        from toki_kg.eval.heldout_set import POSITIVES, NEGATIVES
        report("HELD-OUT", POSITIVES, NEGATIVES, old, new, verbose)
    if "blind" in sets:
        from toki_kg.eval.blind_set import POSITIVES, NEGATIVES
        report("BLIND (run once)", POSITIVES, NEGATIVES, old, new, verbose)
