"""eval_gen.py -- score the interpreter + slot filler on generated cases with ground truth.

Strict: a case is correct only if the intent dispatches to the right command AND the slot dict equals
the truth (case-insensitive, / == \\). An extra slot the truth does not have is an error, so values
the system invented are caught, not forgiven.   Author: MrMIB
"""
import sys
from collections import Counter, defaultdict
from typing import Dict, List

from toki_kg import Interpreter, build_base_graph
from toki_kg.slots import fill, parse
from toki_kg.eval.gen import Case, gen_cases


def _n(v: str) -> str:
    return str(v).strip().lower().replace("/", "\\")


def score_case(it: Interpreter, c: Case) -> Dict:
    r = it.interpret(c.text)
    res = {"case": c, "status": r.status, "intent": r.intent, "slots": {}, "intent_ok": False, "slots_ok": False,
           "missing": [], "kind": ""}
    if r.status != "dispatch":
        res["kind"] = "asked" if r.status == "ask" and any(n == c.intent for n, _ in r.candidates[:2]) else "miss"
        return res
    if r.intent != c.intent:
        res["kind"] = "WRONG-INTENT"
        return res
    res["intent_ok"] = True
    sr = fill(parse(c.text), r.intent, r.trace)
    res["slots"], res["missing"] = sr.args(), sr.missing
    got = {k: _n(v) for k, v in sr.args().items() if v not in (None, "")}
    want = {k: _n(v) for k, v in c.slots.items()}
    res["slots_ok"] = got == want
    res["kind"] = "ok" if res["slots_ok"] else ("MISSING-SLOT" if sr.missing else
                                                   "SPURIOUS-SLOT" if set(got) - set(want) else "WRONG-SLOT")
    return res


def evaluate(cases: List[Case], it: Interpreter = None) -> List[Dict]:
    it = it or Interpreter(build_base_graph())
    return [score_case(it, c) for c in cases]


def report(results: List[Dict], show: int = 25) -> None:
    n = len(results)
    kinds = Counter(r["kind"] for r in results)
    ok = kinds["ok"]
    intent_ok = sum(r["intent_ok"] for r in results)
    print(f"cases={n}  fully-correct={ok} ({ok / n:.1%})  intent-correct={intent_ok} ({intent_ok / n:.1%})")
    print("  outcomes:", dict(kinds))
    for tag in ("seen", "unseen", "order", "hard"):
        sub = [r for r in results if tag in r["case"].tags]
        if sub:
            k = sum(r["kind"] == "ok" for r in sub)
            print(f"  [{tag:6}] {k}/{len(sub)} = {k / len(sub):.1%}")
    by = defaultdict(lambda: [0, 0])
    for r in results:
        by[r["case"].template][1] += 1
        by[r["case"].template][0] += r["kind"] == "ok"
    worst = sorted(by.items(), key=lambda kv: kv[1][0] / kv[1][1])[:12]
    print("  weakest templates:", ", ".join(f"{k} {v[0]}/{v[1]}" for k, v in worst if v[0] < v[1]))
    shown = 0
    for r in results:
        if r["kind"] != "ok" and shown < show:
            c = r["case"]
            print(f"   {r['kind']:13} {c.text!r}\n       want {c.intent} {c.slots}\n       got  {r['intent']} {r['slots']} {r['missing'] or ''}")
            shown += 1


# ---- negatives (must not dispatch) and chains (plan dataflow) ----------------------------------------
def eval_negatives(negs, it=None):
    it = it or Interpreter(build_base_graph())
    bad = []
    for c in negs:
        r = it.interpret(c.text)
        if r.status == "dispatch":
            bad.append((c, r.intent))
    return bad


def eval_chains(chains, it=None):
    from toki_kg.plan import Planner
    it = it or Interpreter(build_base_graph())
    res = []
    for ch in chains:
        pl = Planner(it).plan(ch.text)
        got = [(s.intent, {k: _n(v) for k, v in s.args.items()}) for s in pl.steps]
        want = [(i, {k: _n(v) for k, v in sl.items()}) for i, sl in ch.steps]
        res.append((ch, pl, got == want and pl.status == "ready", got, want))
    return res


def main_extra(seed=1):
    from toki_kg.eval.gen import gen_negatives, gen_chains
    negs = gen_negatives(seed)
    bad = eval_negatives(negs)
    print(f"\nNEGATIVES: {len(negs) - len(bad)}/{len(negs)} correctly refused; false dispatches: {len(bad)}")
    from collections import Counter
    print("  by kind:", dict(Counter(c.tags[1] for c, _ in bad)))
    for c, i in bad[:15]:
        print(f"   DISPATCHED {i:18} <- {c.text!r}")
    ch = eval_chains(gen_chains(seed))
    ok = sum(r[2] for r in ch)
    print(f"\nCHAINS: {ok}/{len(ch)} fully correct plans")
    by = {}
    for c, pl, good, got, want in ch:
        by.setdefault(c.template, [0, 0])
        by[c.template][1] += 1
        by[c.template][0] += good
    print("  by template:", ", ".join(f"{k} {v[0]}/{v[1]}" for k, v in by.items()))
    shown = 0
    for c, pl, good, got, want in ch:
        if not good and shown < 8:
            print(f"   {c.text!r}\n      want {want}\n      got  {got}  status={pl.status} q={pl.question!r}")
            shown += 1


if __name__ == "__main__":
    seed = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    per = int(sys.argv[2]) if len(sys.argv) > 2 else 6
    report(evaluate(gen_cases(seed, per)), show=int(sys.argv[3]) if len(sys.argv) > 3 else 25)
    main_extra(seed)
