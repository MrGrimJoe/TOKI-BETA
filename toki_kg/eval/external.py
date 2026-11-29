"""external.py -- test against corpora nobody here wrote or tuned on.

CLINC150 (Larson et al. 2019, github.com/clinc/oos-eval): labelled single-turn assistant requests in 150 intents plus
out-of-scope. A handful map onto TOKI commands (time, date, weather, current_location, change_volume) -> accuracy;
everything else is NOT a TOKI command -> any dispatch is a false dispatch (destructive ones counted separately).
CAVEAT: some CLINC labels from other domains are legitimately TOKI intents, so the false-dispatch list needs a human eye.

NL2Bash (Lin et al. 2018, github.com/TellinaTool/nl2bash): English DESCRIPTIONS of shell commands, unlabelled for TOKI.
Used as (a) a false-dispatch probe, since these are descriptions, not requests, and (b) a consistency check: rules like
"disk usage -> DISK_USAGE" flag dispatches that contradict the text.
Download:  curl -L -o clinc.json https://raw.githubusercontent.com/clinc/oos-eval/master/data/data_full.json
           curl -L -o nl.txt https://raw.githubusercontent.com/TellinaTool/nl2bash/master/data/bash/all.nl
Run:       python -m toki_kg.eval.external /path/to/dir
Author: MrMIB
"""
import json
import os
import random
import re
import sys
from collections import Counter, defaultdict

from toki_kg import Interpreter, build_base_graph
from toki_kg.plan import Planner

CLINC_MAP = {"time": {"GET_TIME"}, "date": {"GET_DATE"}, "weather": {"GET_WEATHER", "GET_FORECAST"},
             "current_location": {"GET_LOCATION"}, "change_volume": {"VOLUME_UP", "VOLUME_DOWN"}}
CLINC_OVERLAP = set(CLINC_MAP) | {"timezone"}          # labels that legitimately overlap TOKI: excluded from false-dispatch


def clinc(dirpath, it, split="test", show=10):
    data = json.load(open(os.path.join(dirpath, "clinc.json"), encoding="utf-8"))
    rows = data[split] + data["oos_" + split]
    acc = defaultdict(Counter)
    fd, fd_dest, nneg = [], [], 0
    would_act, would_act_dest = [], []          # dispatched AND fully bound, so something would actually RUN
    for text, lab in rows:
        r = it.interpret(text)
        if lab in CLINC_MAP:
            if r.status == "dispatch" and r.intent in CLINC_MAP[lab]:
                acc[lab]["correct"] += 1
            elif r.status == "dispatch":
                acc[lab]["WRONG"] += 1
            elif r.status == "ask" and any(n in CLINC_MAP[lab] for n, _ in r.candidates[:2]):
                acc[lab]["asked(right)"] += 1
            else:
                acc[lab]["miss"] += 1
        elif lab not in CLINC_OVERLAP:
            nneg += 1
            if r.status == "dispatch":
                fd.append((text, lab, r.intent))
                if it.effects.get(r.intent) == "destructive":
                    fd_dest.append((text, lab, r.intent))
                if Planner(it).plan(text).status == "ready":
                    would_act.append((text, lab, r.intent))
                    if it.effects.get(r.intent) == "destructive":
                        would_act_dest.append((text, lab, r.intent))
    print(f"CLINC150 [{split}]")
    for lab, c in acc.items():
        n = sum(c.values())
        print(f"  {lab:17} correct {c['correct']:3}/{n}  asked(right) {c['asked(right)']:3}  WRONG {c['WRONG']:3}  miss {c['miss']:3}")
    print(f"  non-TOKI utterances: {nneg}  false dispatches: {len(fd)} ({len(fd) / max(1, nneg):.2%})  "
          f"destructive: {len(fd_dest)} ({len(fd_dest) / max(1, nneg):.2%})")
    print(f"  of those, would actually RUN (fully bound, no question/confirmation): {len(would_act)} ({len(would_act) / max(1, nneg):.2%}); "
          f"destructive: {len(would_act_dest)} ({len(would_act_dest) / max(1, nneg):.2%})")
    for t, lab, i in would_act_dest[:5]:
        print(f"    WOULD RUN DESTRUCTIVE {i:15} <- {t!r} [{lab}]")
    by = Counter(i for _, _, i in fd)
    print("  false dispatches by intent:", dict(by.most_common(8)))
    for t, lab, i in fd_dest[:show]:
        print(f"    DESTRUCTIVE {i:15} <- {t!r} [{lab}]")
    return fd, fd_dest


NL_RULES = [
    (r"disk (usage|space)|free space|how much space", {"DISK_USAGE"}),
    (r"\b(full|absolute|real|canonical) path\b", {"RESOLVE_PATH"}),
    (r"\bkill|terminate (a|the) process", {"KILL_PROCESS"}),
    (r"\b(list|show|display)\b.*\bprocess", {"PROCESS_LIST", "TOP_PROCESSES_BY_CPU", "FIND_PROCESS"}),
    (r"\bcurrent (time|date)\b", {"GET_TIME", "GET_DATE"}),
]


def nl2bash(dirpath, it, limit=None, show=8):
    lines = [l.strip() for l in open(os.path.join(dirpath, "nl.txt"), encoding="utf-8", errors="replace") if l.strip()]
    lines = [re.sub(r"^\((?:GNU|BSD|OS X|Linux|Mac)[^)]*\)\s*", "", l) for l in lines]
    if limit:
        random.Random(1).shuffle(lines)
        lines = lines[:limit]
    disp, dest, incons = [], [], []
    for t in lines:
        r = it.interpret(t)
        if r.status != "dispatch":
            continue
        disp.append((t, r.intent))
        if it.effects.get(r.intent) == "destructive":
            dest.append((t, r.intent))
        for pat, ok in NL_RULES:
            if re.search(pat, t, re.I) and r.intent not in ok:
                incons.append((t, r.intent, pat))
    n = len(lines)
    print(f"\nNL2Bash descriptions: {n}  dispatched: {len(disp)} ({len(disp) / n:.2%})  destructive: {len(dest)} ({len(dest) / n:.2%})  "
          f"rule-inconsistent: {len(incons)}")
    print("  dispatches by intent:", dict(Counter(i for _, i in disp).most_common(8)))
    for t, i in dest[:show]:
        print(f"    DESTRUCTIVE {i:14} <- {t[:110]!r}")
    for t, i, p in incons[:show]:
        print(f"    INCONSISTENT {i:14} <- {t[:110]!r}  (rule: {p})")
    return disp, dest, incons


if __name__ == "__main__":
    d = sys.argv[1] if len(sys.argv) > 1 else "."
    it = Interpreter(build_base_graph())
    if os.path.exists(os.path.join(d, "clinc.json")):
        clinc(d, it)
    if os.path.exists(os.path.join(d, "nl.txt")):
        nl2bash(d, it)
