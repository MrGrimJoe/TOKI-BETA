"""
mutation.py -- test the TESTS by breaking the knowledge.

Each mutant makes ONE small change to the reasoner's data: delete an alias, drop a frame veto, remove a
concept from a command's accept-list, delete a marker cue from an argument, flip a required flag, remove a sense
rule or alias gate. The whole evaluation arsenal (generated cases, contrastive negatives, chains, and the four
older eval sets) is re-run; if no outcome changes, the mutant SURVIVED.

  killed    some test noticed the knowledge was gone      -> that knowledge is protected
  survived  nothing noticed                               -> dead data, a redundant alias, or an untested rule

A survivor is not automatically a bug (many aliases overlap), but a LIST of survivors is a to-do list of
knowledge that no test would defend.   Author: MrMIB
"""
import copy
import random
import sys
import time
from collections import Counter, defaultdict

from toki_kg import Interpreter, build_base_graph
from toki_kg import ontology_extension as ext
from toki_kg import slot_schema as sc
from toki_kg.plan import Planner
from toki_kg.slots import fill, parse
from toki_kg.eval import blind_set, blind_set2, blind_set3, blind_set4, heldout_set
from toki_kg.eval.gen import gen_cases, gen_negatives, gen_chains
from toki_kg.eval.probes import PROBES, PLANS


def corpus():
    texts = [c.text for c in gen_cases(41, 3)] + [c.text for c in gen_negatives(41, 1)]
    for ds in (heldout_set, blind_set, blind_set2, blind_set3, blind_set4):
        texts += [t for t, _ in ds.POSITIVES] + list(ds.NEGATIVES)
    texts += PROBES
    chains = [c.text for c in gen_chains(41, 2)] + PLANS
    return texts, chains


def outcomes(texts, chains):
    it = Interpreter(build_base_graph())
    out = []
    for t in texts:
        r = it.interpret(t)
        if r.status == "dispatch":
            sr = fill(parse(t), r.intent, r.trace)
            # everything a test could assert on: values, what is missing, the question, risks, unsupported arguments
            out.append((r.status, r.intent, tuple(sorted(sr.args().items())), tuple(sr.missing), sr.question,
                        tuple(sr.risks), tuple(sr.unsupported), tuple(sorted(v.ref or "" for v in sr.pending()))))
        else:
            out.append((r.status, None, tuple(c[0] for c in r.candidates[:2]), r.question))
    for t in chains:
        pl = Planner(it).plan(t)
        out.append(tuple((s.intent, tuple(sorted(s.args.items())), s.status) for s in pl.steps) + (pl.status, pl.question))
    return out


def _mutants(rnd, n):
    """Yield (category, description, apply, undo)."""
    M = []
    for concept, aliases in ext.EXTRA_ALIASES.items():
        for a in aliases:
            M.append(("alias", f"drop alias {a!r} from {concept}", ("EXTRA_ALIASES", concept, a)))
    for intent, patch in ext.FRAME_PATCH.items():
        for f in patch.get("add_forbidden", []):
            M.append(("veto", f"drop veto {f} from {intent}", ("FRAME_PATCH.forb", intent, f)))
        if patch.get("alt"):
            M.append(("frame", f"drop alt frame of {intent}", ("FRAME_PATCH.alt", intent, None)))
    for intent, cs in ext.ACCEPTS.items():
        for c in cs:
            M.append(("accepts", f"{intent} no longer accepts {c}", ("ACCEPTS", intent, c)))
    for w in ext.SENSE_RULES:
        M.append(("sense", f"drop sense rule {w!r}", ("SENSE_RULES", w, None)))
    for k in ext.ALIAS_GATES:
        M.append(("gate", f"drop alias gate {k}", ("ALIAS_GATES", k, None)))
    for intent, specs in sc.SCHEMA.items():
        for i, sp in enumerate(specs):
            for cue in sp["cues"]:
                M.append(("cue", f"{intent}.{sp['slot']} loses cue {cue!r}", ("CUE", (intent, i), cue)))
            if sp["required"]:
                M.append(("required", f"{intent}.{sp['slot']} becomes optional", ("REQ", (intent, i), None)))
    rnd.shuffle(M)
    return M[:n]


def apply(m):
    kind, a, b = m[2]
    if kind == "EXTRA_ALIASES":
        ext.EXTRA_ALIASES[a].remove(b)
        return lambda: ext.EXTRA_ALIASES[a].append(b)
    if kind == "FRAME_PATCH.forb":
        ext.FRAME_PATCH[a]["add_forbidden"].remove(b)
        return lambda: ext.FRAME_PATCH[a]["add_forbidden"].append(b)
    if kind == "FRAME_PATCH.alt":
        old = ext.FRAME_PATCH[a].pop("alt")
        return lambda: ext.FRAME_PATCH[a].__setitem__("alt", old)
    if kind == "ACCEPTS":
        ext.ACCEPTS[a].remove(b)
        return lambda: ext.ACCEPTS[a].append(b)
    if kind == "SENSE_RULES":
        old = ext.SENSE_RULES.pop(a)
        return lambda: ext.SENSE_RULES.__setitem__(a, old)
    if kind == "ALIAS_GATES":
        old = ext.ALIAS_GATES.pop(a)
        return lambda: ext.ALIAS_GATES.__setitem__(a, old)
    if kind == "CUE":
        intent, i = a
        sc.SCHEMA[intent][i]["cues"].discard(b)
        return lambda: sc.SCHEMA[intent][i]["cues"].add(b)
    if kind == "REQ":
        intent, i = a
        sc.SCHEMA[intent][i]["required"] = False
        return lambda: sc.SCHEMA[intent][i].__setitem__("required", True)
    raise ValueError(kind)


def main(n=80, seed=5):
    texts, chains = corpus()
    base = outcomes(texts, chains)
    print(f"corpus: {len(texts)} messages + {len(chains)} chains; baseline built")
    rnd = random.Random(seed)
    res = Counter()
    by = defaultdict(Counter)
    survivors = []
    t0 = time.time()
    for m in _mutants(rnd, n):
        undo = apply(m)
        try:
            got = outcomes(texts, chains)
        finally:
            undo()
        killed = got != base
        res["killed" if killed else "survived"] += 1
        by[m[0]]["killed" if killed else "survived"] += 1
        if not killed:
            survivors.append(m[1])
    tot = sum(res.values())
    print(f"mutants: {tot}   killed: {res['killed']} ({res['killed'] / tot:.0%})   survived: {res['survived']}   "
          f"[{time.time() - t0:.0f}s]")
    for k, v in sorted(by.items()):
        print(f"  {k:9} killed {v['killed']:3} / {v['killed'] + v['survived']:3}")
    print("\nSURVIVORS (knowledge no test defends):")
    for s in survivors:
        print("  -", s)
    return res, survivors


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 80, int(sys.argv[2]) if len(sys.argv) > 2 else 5)
