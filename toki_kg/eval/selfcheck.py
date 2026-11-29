"""selfcheck.py -- route every Tier-A phrasing with the lexical (memorised phrasing) signal switched OFF.

The interpreter normally blends graph reasoning with similarity to known phrasings. Scoring the
phrasings WITH that similarity is circular (it has seen them). With w_lex = lex_only_weight = 0 only the
frames, concepts and rules can decide, so the score is a fair measure of REASONING, and the failures are
exactly the intents whose frames/aliases are missing knowledge.   Author: MrMIB
"""
import importlib.util
import sys
from collections import Counter, defaultdict

from toki_kg import Interpreter, build_base_graph


def load_phrasings(path="graph_source_data/tier_a_phrasings.py"):
    spec = importlib.util.spec_from_file_location("ph", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m.TIER_A_PHRASINGS


def run(frames_only=True, verbose=False):
    it = Interpreter(build_base_graph())
    if frames_only:
        it.p.w_lex = 0.0
        it.p.lex_only_weight = 0.0
    ph = load_phrasings()
    res, per = Counter(), defaultdict(lambda: Counter())
    bad = []
    for intent, texts in ph.items():
        for t in texts:
            r = it.interpret(t)
            if r.status == "dispatch":
                k = "correct" if r.intent == intent else "WRONG"
            elif r.status == "ask":
                k = "asked(right)" if intent in [n for n, _ in r.candidates[:2]] else "asked(wrong)"
            else:
                k = "miss"
            res[k] += 1
            per[intent][k] += 1
            if k in ("WRONG", "miss", "asked(wrong)"):
                bad.append((intent, t, k, r.intent or (r.candidates[0][0] if r.candidates else None)))
    return res, per, bad


if __name__ == "__main__":
    n = sum(len(v) for v in load_phrasings().values())
    for mode in (False, True):
        res, per, bad = run(frames_only=mode)
        c = res["correct"]
        print(f"{'FRAMES-ONLY' if mode else 'WITH phrasing similarity'}: {c}/{n} = {c / n:.1%}   {dict(res)}")
    if len(sys.argv) > 1:
        weak = sorted(per.items(), key=lambda kv: kv[1]["correct"] / max(1, sum(kv[1].values())))[:12]
        print("\nweakest intents (frames-only):")
        for k, v in weak:
            print(f"  {k:28} {v['correct']}/{sum(v.values())}")
        print("\nWRONG dispatches (frames-only):")
        for intent, t, kind, got in bad:
            if kind == "WRONG":
                print(f"  want {intent:26} got {got:26} <- {t!r}")
