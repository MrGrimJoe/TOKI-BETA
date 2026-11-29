"""
python -m toki_kg.shadow_report [toki_shadow_log.jsonl]

Summarises a shadow-mode log: where the old router and toki_kg disagree on real prompts, grouped by the kind of
disagreement, so you can decide whether to switch (TOKI_ROUTER=kg).

Author: MrMIB
"""
import collections
import json
import sys


def main(path: str = "toki_shadow_log.jsonl") -> None:
    rows = []
    try:
        for line in open(path, encoding="utf-8"):
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    except OSError:
        print(f"no log at {path} (run the app with TOKI_ROUTER=shadow first)")
        return
    groups = collections.defaultdict(list)
    for r in rows:
        if r["old"] and r["new"]:
            k = "both dispatched, different intent"
        elif r["new"] and not r["old"]:
            k = "only toki_kg dispatched"
        elif r["old"] and not r["new"]:
            k = "only the old router dispatched"
        else:
            k = "neither dispatched (different question)"
        groups[k].append(r)
    print(f"{len(rows)} logged disagreements")
    for k, rs in sorted(groups.items(), key=lambda x: -len(x[1])):
        print(f"\n== {k}: {len(rs)}")
        for r in rs[:25]:
            print(f"  {r['text']!r}: old={r['old']} new={r['new']}")
    c = collections.Counter((r["old"], r["new"]) for r in rows if r["old"] and r["new"])
    if c:
        print("\nmost common swaps (old -> new):")
        for (o, n), k in c.most_common(10):
            print(f"  {o} -> {n}: {k}")


if __name__ == "__main__":
    main(*sys.argv[1:2])
