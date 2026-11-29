"""Candidate generation + ranking against a Tree. Pure-python, inverted-index driven:
cost scales with the number of nodes that share a token with the instruction, not tree size."""
from __future__ import annotations
import difflib, math
from dataclasses import dataclass
from . import lang

ACCEPT = 0.50          # act on a candidate at/above this
MARGIN = 0.06          # top-2 closer than this (and different nodes) => ambiguous

AFFINITY = {
    "navigate": {"ListItem": 1, "TabItem": 1, "Hyperlink": 1, "Button": 1, "MenuItem": 1, "TreeItem": 1, "SplitButton": 1,
                 "CheckBox": .7, "RadioButton": .7, "DataItem": 1, "Edit": .3, "ComboBox": .5, "_": .25},
    "set_state": {"CheckBox": 1, "RadioButton": 1, "Button": .3, "ListItem": .3, "MenuItem": .3, "_": .2},
    "type": {"Edit": 1, "Document": 1, "ComboBox": .9, "_": .08},
    "search": {"Edit": 1, "ComboBox": .8, "_": .08},
}
AFFINITY["click"] = AFFINITY["select"] = AFFINITY["activate"] = AFFINITY["close"] = AFFINITY["navigate"]


@dataclass(slots=True)
class Cand:
    node: object
    score: float
    lex: float
    mem: float = 0.0
    why: str = ""


def _fuzzy(tree, t):
    cache = tree.__dict__.setdefault("_fz", {})
    if t not in cache:
        m = difflib.get_close_matches(t, tree.vocab, n=1, cutoff=0.84) if len(t) >= 5 else []
        cache[t] = m[0] if m else None
    return cache[t]


def rank(tree, inst, mem_hits=None, exclude=(), limit=5, intent=None):
    intent = intent or inst.intent
    aff = AFFINITY.get(intent, AFFINITY["navigate"])
    T = list(dict.fromkeys(inst.target))
    if not T and not mem_hits:
        return []
    nongen = [t for t in T if t not in lang.GENERIC]
    n_all = max(1, len(tree.nodes))
    wt = {}
    for t in T:
        idf = math.log(2 + n_all / (1 + tree.df.get(t, 0)))
        wt[t] = idf * (0.3 if (t in lang.GENERIC and nongen) else 1.0)
    wsum = sum(wt.values()) or 1.0

    pool, tokmap = set(), {}
    for t in T:
        ids = tree.by_tok.get(t)
        if ids is None:
            f = _fuzzy(tree, t)
            if f:
                tokmap[t] = f
                ids = tree.by_tok.get(f)
        if ids:
            pool.update(ids)
    mem_hits = mem_hits or {}
    if mem_hits:
        pool.update(n.id for n in tree.nodes if n.visible and (n.ckey, tree.pkey(n)) in mem_hits)

    out = []
    ng = set(nongen)
    for nid in pool:
        n = tree.nodes[nid]
        if nid in exclude or not n.visible or not tree.in_modal(n):
            continue
        ntoks = set(n.toks)
        atoks = set(n.atoks)
        anc = None
        cov = 0.0
        for t in T:
            tt = tokmap.get(t, t)
            if tt in ntoks:
                m = 1.0 if tt == t else 0.9
            elif tt in atoks:
                m = 0.6
            else:
                if anc is None:
                    anc = set()
                    for a in tree.ancestors(n, 3):
                        anc.update(a.toks)
                m = 0.25 if tt in anc else 0.0
            cov += wt[t] * m
        cov /= wsum
        extras = len([x for x in ntoks if x not in lang.GENERIC and x not in T and x not in tokmap.values()])
        lex = cov / (1 + 0.12 * extras)
        if ng and ng == {x for x in ntoks if x not in lang.GENERIC}:
            lex += 0.08
        if inst.scope:
            if anc is None:
                anc = set()
                for a in tree.ancestors(n, 3):
                    anc.update(a.toks)
            sc = set(inst.scope)
            ctx = anc | {x for a in tree.ancestors(n, 3) for x in a.atoks}
            lex = lex * 1.15 if sc & ctx else lex * 0.8
        a_mult = aff.get(n.ctype, aff["_"])
        if intent == "set_state" and (n.toggle is not None or "Toggle" in n.patterns):
            a_mult = 1.0
        if intent in ("navigate", "click", "select", "activate") and not n.interactive:
            a_mult = min(a_mult, 0.25)
        if not n.enabled:
            a_mult *= 0.3
        s = min(lex, 1.0) * a_mult
        mem_s, why = 0.0, "lexical"
        mh = mem_hits.get((n.ckey, tree.pkey(n)))
        if mh and n.enabled:
            mem_s = mh[0]
            if mem_s > s:
                s, why = mem_s, "memory"
        if s > 0.05:
            out.append(Cand(n, s, lex, mem_s, why))
    out.sort(key=lambda c: (-c.score, c.node.id))
    return out[:limit]


def is_ambiguous(cands):
    if len(cands) < 2:
        return False
    a, b = cands[0], cands[1]
    return a.score >= ACCEPT and (a.score - b.score) < MARGIN
