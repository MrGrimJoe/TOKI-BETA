"""
build.py -- assembles the base knowledge graph from TOKI's existing data.

Sources (nothing is re-authored):
  graph_source_data/tier_a_commands.json     commands, descriptions, slots
  graph_source_data/tier_a_components.py     concepts, aliases, command frames
  graph_source_data/tier_a_phrasings.py      example phrasings (statistical signal)
  toki_kg/ontology_extension.py              implications, defaults, senses, entities

Graph schema
  Concept   -- an action/object/context/modifier/entity idea
  Alias     -- a word or phrase  -[EVOKES]->  Concept
  Command   -- a Tier A intent; carries a tf-idf vector from its phrasings
      Command -[REQUIRES|ANY_OF|FORBIDS {frame}]-> Concept
      Command -[CONFUSABLE_WITH]-> Command   (frames share concepts)
  Concept -[IMPLIES w]-> Concept
  Rule    -[IF|UNLESS|THEN]-> Concept        (default reasoning)
  SenseRule -[VERB_SENSE|NOUN_SENSE]-> Concept
  Entity  -[INSTANCE_OF]-> Concept

The base graph is read-only at runtime. Anything learned about a user lives
in user.py's separate overlay and can never change this graph.

Author: MrMIB
"""
import importlib.util
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List, Optional

from .graph import KnowledgeGraph
from .text import STOPWORDS, normalize
from . import ontology_extension as ext


def _load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _tokens(text: str) -> List[str]:
    return normalize(text).split()


def build_base_graph(repo_root: Optional[Path] = None) -> KnowledgeGraph:
    root = Path(repo_root) if repo_root else Path(__file__).resolve().parent.parent
    data = root / "graph_source_data"
    commands = json.loads((data / "tier_a_commands.json").read_text(encoding="utf-8"))
    comps = _load_module(data / "tier_a_components.py", "_toki_components")
    phr = _load_module(data / "tier_a_phrasings.py", "_toki_phrasings")

    g = KnowledgeGraph()

    # ---- concepts and aliases ------------------------------------------
    concept_aliases: Dict[str, List[str]] = defaultdict(list)
    for cid, c in comps.COMPONENTS.items():
        g.add_node(f"c:{cid}", "Concept", kind=c["category"], canonical=c["canonical_name"])
        concept_aliases[cid] += list(c["aliases"])
    for cid, (kind, aliases) in ext.NEW_CONCEPTS.items():
        g.add_node(f"c:{cid}", "Concept", kind=kind, canonical=cid)
        concept_aliases[cid] += list(aliases)
    for cid, aliases in ext.EXTRA_ALIASES.items():
        concept_aliases[cid] += list(aliases)
    for kind, names in ext.ENTITIES.items():
        ccid = f"ENTITY_{kind.upper()}"
        for name in names:
            eid = f"e:{kind}:{name}"
            g.add_node(eid, "Entity", kind=kind, name=name)
            g.add_edge(eid, "INSTANCE_OF", f"c:{ccid}")
            concept_aliases[ccid].append(name)

    for cid, aliases in concept_aliases.items():
        for a in dict.fromkeys(aliases):
            toks = _tokens(a)
            if not toks:
                continue
            aid = "a:" + " ".join(toks)
            g.add_node(aid, "Alias", tokens=toks)
            if not any(e.dst == f"c:{cid}" for e in g.out(aid, "EVOKES")):
                g.add_edge(aid, "EVOKES", f"c:{cid}", 1.0)

    # ---- implications, defaults, senses ----------------------------------
    for src, dst, w in ext.IMPLIES:
        g.add_edge(f"c:{src}", "IMPLIES", f"c:{dst}", w)
    for i, rule in enumerate(ext.DEFAULTS):
        rid = f"r:default:{i}"
        g.add_node(rid, "Rule")
        for c in rule["if"]:
            g.add_edge(rid, "IF", f"c:{c}")
        for c in rule.get("unless", []):
            g.add_edge(rid, "UNLESS", f"c:{c}")
        concept, w = rule["then"]
        g.add_edge(rid, "THEN", f"c:{concept}", w)
    for word, sense in ext.SENSE_RULES.items():
        sid = f"s:{word}"
        g.add_node(sid, "SenseRule", word=word)
        g.add_edge(sid, "VERB_SENSE", f"c:{sense['verb']}")
        g.add_edge(sid, "NOUN_SENSE", f"c:{sense['noun']}")

    # ---- tf-idf vectors from the phrasing corpus -------------------------
    docs: Dict[str, Counter] = {}
    for name, phrasings in phr.TIER_A_PHRASINGS.items():
        cnt: Counter = Counter()
        for p in phrasings:
            for t in _tokens(p):
                if t not in STOPWORDS:
                    cnt[t] += 1
        docs[name] = cnt
    n_docs = len(docs)
    df: Counter = Counter()
    for cnt in docs.values():
        df.update(cnt.keys())
    idf = {w: math.log((n_docs + 1) / (d + 1)) + 1.0 for w, d in df.items()}
    g.add_node("meta:idf", "Meta", idf=idf)

    # ---- commands and frames ---------------------------------------------
    for c in commands:
        name = c["name"]
        slots = [v.strip('"') for v in c.get("variables", [])]
        vec = {w: n * idf[w] for w, n in docs.get(name, Counter()).items()}
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        vec = {w: v / norm for w, v in vec.items()}
        g.add_node(f"cmd:{name}", "Command", name=name, category=c["category"],
                   description=c["description"], slots=slots,
                   effect=ext.EFFECTS.get(name, "read"), vec=vec)

    def add_frame(name: str, frame: dict, idx: int) -> None:
        for rel, key in (("REQUIRES", "required"), ("ANY_OF", "any_of"), ("FORBIDS", "forbidden")):
            for cid in frame.get(key, []):
                g.add_edge(f"cmd:{name}", rel, f"c:{cid}", 1.0, frame=idx, fw=frame.get("weight", 1.0))

    for name, frame in comps.INTENT_COMPONENT_MAP.items():
        if f"cmd:{name}" not in g.nodes:
            continue
        patch = ext.FRAME_PATCH.get(name, {})
        base = patch.get("replace", frame)
        add_frame(name, base, 0)
        if "add_forbidden" in patch:
            add_frame(name, {"forbidden": patch["add_forbidden"]}, 0)
        for k, alt in enumerate(patch.get("alt", []), start=1):
            add_frame(name, alt, k)
            # alternatives inherit the base frame's conflicts
            add_frame(name, {"forbidden": base.get("forbidden", []), "weight": alt.get("weight", 1.0)}, k)

    for name, cids in ext.ACCEPTS.items():
        for cid in cids:
            g.add_edge(f"cmd:{name}", "ACCEPTS", f"c:{cid}")
    for name, cids in ext.SUPPORTED_BY.items():
        for cid in cids:
            g.add_edge(f"cmd:{name}", "SUPPORTED_BY", f"c:{cid}")

    # ---- confusable pairs (diagnostic + used to word clarifying questions)
    cmds = [n for n in g.nodes if n.startswith("cmd:")]
    sets = {n: {e.dst for e in g.out(n) if e.rel in ("REQUIRES", "ANY_OF")} for n in cmds}
    for a in cmds:
        for b in cmds:
            if a < b and sets[a] and sets[b]:
                j = len(sets[a] & sets[b]) / len(sets[a] | sets[b])
                if j >= 0.5:
                    g.add_edge(a, "CONFUSABLE_WITH", b, j)
                    g.add_edge(b, "CONFUSABLE_WITH", a, j)
    return g
