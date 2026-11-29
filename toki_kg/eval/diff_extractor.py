"""diff_extractor.py -- three-way differential: truth vs toki_kg.slots vs the repo's regex extractor.

For each generated case we know the right slot values. We score BOTH extractors against that truth, slot by
slot, and classify:  both-right | ours-only | oracle-only | both-wrong.  'oracle-only' rows are bugs in
toki_kg; 'ours-only' rows are bugs the regex extractor has. Path-like values are compared by their last
component, because the old extractor resolves against the real filesystem (sandbox paths differ).
Run from the repo root (needs extractor.py).   Author: MrMIB
"""
import os
import re
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.getcwd())
from toki_kg import Interpreter, build_base_graph
from toki_kg.slots import fill, parse
from toki_kg.eval.gen import gen_cases

PATHY = {"path", "dest", "new_name", "root", "filename"}


def norm(slot, v):
    v = str(v).strip().lower().replace("/", "\\")
    if slot in PATHY:
        v = re.split(r"[\\]", v.rstrip("\\"))[-1]
    return v


def run(seed=31, per=6, show=12):
    import extractor as ex
    it = Interpreter(build_base_graph())
    cases = gen_cases(seed, per, wrap=False)
    tally = Counter()
    per_slot = defaultdict(Counter)
    oracle_only, ours_only = [], []
    skipped = 0
    for c in cases:
        r = it.interpret(c.text)
        if r.status != "dispatch" or r.intent != c.intent:
            skipped += 1
            continue
        ours = fill(parse(c.text), c.intent, r.trace).args()
        try:
            theirs = ex.extract_slots(c.intent, c.text) or {}
        except Exception:
            skipped += 1
            continue
        for slot, want in c.slots.items():
            w = norm(slot, want)
            o_ok = slot in ours and norm(slot, ours[slot]) == w
            t_ok = slot in theirs and norm(slot, theirs[slot]) == w
            k = "both-right" if o_ok and t_ok else "ours-only" if o_ok else "oracle-only" if t_ok else "both-wrong"
            tally[k] += 1
            per_slot[c.template.split("/")[0] + "." + slot][k] += 1
            if k == "oracle-only":
                oracle_only.append((c.text, slot, want, ours.get(slot), theirs.get(slot)))
            if k == "ours-only":
                ours_only.append((c.text, slot, want, ours.get(slot), theirs.get(slot)))
    n = sum(tally.values())
    print(f"slots compared: {n}  (cases skipped: {skipped})")
    for k in ("both-right", "ours-only", "oracle-only", "both-wrong"):
        print(f"  {k:12} {tally[k]:4} ({tally[k] / n:.1%})")
    print(f"  accuracy  toki_kg.slots {(tally['both-right'] + tally['ours-only']) / n:.1%}   "
          f"regex extractor {(tally['both-right'] + tally['oracle-only']) / n:.1%}")
    print("\nORACLE-ONLY (bugs in toki_kg):")
    for t in oracle_only[:show]:
        print(f"  {t[0]!r}\n      {t[1]}: want {t[2]!r}  ours {t[3]!r}  oracle {t[4]!r}")
    print("\nOURS-ONLY (bugs in the regex extractor), a sample:")
    seen = set()
    for t in ours_only:
        key = (t[1], t[0].split()[0])
        if key in seen:
            continue
        seen.add(key)
        if len(seen) <= show:
            print(f"  {t[0]!r}\n      {t[1]}: want {t[2]!r}  ours {t[3]!r}  oracle {t[4]!r}")
    return tally


if __name__ == "__main__":
    run(int(sys.argv[1]) if len(sys.argv) > 1 else 31)
