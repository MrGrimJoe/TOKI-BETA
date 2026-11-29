"""
engine.py -- the reasoning layer: message in, explained decision out.

Pipeline (all deterministic, no model, no network):
  1. features   slot-like values pulled out (file names, paths, urls, numbers),
                tokens, question/imperative/deictic/negation flags
  2. activate   words and phrases light up Concepts through Alias edges
                (spans remember which tokens each concept explains)
  3. disambiguate  verb/noun sense rules; known entities (apps) light up
  4. infer      IMPLIES edges and DEFAULT rules extend the activation
  5. negate     "don't delete" must never dispatch DELETE
  6. score      every command: frame fit x (frame + phrasing similarity) x
                how much of the message the command explains, plus a capped
                personal-overlay nudge
  7. decide     dispatch only on a confident AND clear win; otherwise ask a
                question built from the graph, or miss (fall through)

Why this is not just another bag-of-words router:
  * frames are STRUCTURE (needs an action AND an object, vetoed by conflicts),
    so "lock the door" or "make me a sandwich" fail on structure, not on a
    tuned threshold;
  * scoring is graded, not binary: partial frame fit still ranks, which fixes
    the brittleness the earlier component router had;
  * the same phrasing corpus feeds a statistical signal, so this is a superset
    of the TF-IDF router rather than a replacement for what already worked;
  * every decision carries a Trace saying exactly why.

Author: MrMIB
"""
import copy
import math
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from .graph import KnowledgeGraph
from .text import (DEICTIC, DETERMINERS, LIGHT, MODALS, STOPWORDS, Features, edit_distance, extract, variants)
from . import ontology_extension as ext
from .user import Session, UserModel

try:  # TOKI's curated synonym table, when running inside the repo
    from synonyms import expand_synonyms as _expand_synonyms
except Exception:  # pragma: no cover - standalone use
    def _expand_synonyms(words):
        return set(words)


@dataclass
class Params:
    w_frame: float = 0.6
    w_lex: float = 0.4
    lex_only_weight: float = 0.6
    cover_floor: float = 0.30
    slot_absorb: float = 0.5        # an unexplained word counts this much if the command has a slot
    theta_dispatch: float = 0.62
    theta_ask: float = 0.40
    margin: float = 0.10
    theta_struct: float = 0.50      # lower bar when structure is perfect and the win is large
    struct_gap: float = 0.25
    theta_dominant: float = 0.50    # a lone strong candidate far ahead of everything else
    dominant_gap: float = 0.30
    user_cap: float = 0.12
    user_scale: float = 0.25


@dataclass
class Candidate:
    intent: str
    score: float = 0.0
    frame: float = 0.0
    lex: float = 0.0
    cover: float = 1.0
    user: float = 0.0
    veto: Optional[str] = None
    unexplained: List[str] = field(default_factory=list)


@dataclass
class Trace:
    text: str
    tokens: List[str] = field(default_factory=list)
    activations: Dict[str, Tuple[float, str]] = field(default_factory=dict)   # concept -> (weight, why)
    inferred: List[str] = field(default_factory=list)
    negated: List[str] = field(default_factory=list)
    candidates: List[Candidate] = field(default_factory=list)
    decision: str = ""
    reason: str = ""
    # exposed for slot filling (slots.py): which tokens each active concept explained
    spans: Dict[str, Set[int]] = field(default_factory=dict)
    act: Dict[str, float] = field(default_factory=dict)
    feats: Optional[Features] = None
    fuzzy: Dict[int, Tuple[str, str]] = field(default_factory=dict)   # token index -> (typed, understood as)
    name_values: Set[int] = field(default_factory=set)   # per CALL, never per instance (no shared state between threads)
    shield: Set[int] = field(default_factory=set)     # tokens inside a name: values, never commands

    def explain(self, top: int = 3) -> str:
        out = [f'"{self.text}"  ->  {self.decision}: {self.reason}']
        for cid, (w, why) in sorted(self.activations.items(), key=lambda kv: -kv[1][0]):
            out.append(f"  concept {cid} ({w:.2f}) <- {why}")
        out += [f"  inferred: {s}" for s in self.inferred]
        out += [f"  negated: {s}" for s in self.negated]
        for c in self.candidates[:top]:
            if c.veto:
                out.append(f"  {c.intent}: VETO ({c.veto})")
            else:
                out.append(f"  {c.intent}: {c.score:.2f} = frame {c.frame:.2f}, phrasing {c.lex:.2f}, "
                           f"explains {c.cover:.0%} of message, you {c.user:+.2f}"
                           + (f"  [unexplained: {', '.join(c.unexplained)}]" if c.unexplained else ""))
        return "\n".join(out)


@dataclass
class Interpretation:
    status: str                       # "dispatch" | "ask" | "miss"
    intent: Optional[str]
    candidates: List[Tuple[str, float]]
    question: Optional[str]
    trace: Trace
    unknown_words: List[str] = field(default_factory=list)
    refs: Dict[str, str] = field(default_factory=dict)

    def as_router_result(self):
        """Same contract as GraphRouter.classify / classify_or_ask."""
        if self.status == "dispatch":
            return {"intent": self.intent}
        if self.status == "ask":
            return {"ask": self.question, "unknown_words": self.unknown_words}
        return None


class Interpreter:
    def __init__(self, graph: KnowledgeGraph, user: Optional[UserModel] = None,
                 session: Optional[Session] = None, params: Optional[Params] = None) -> None:
        self.g = graph
        self.user = user
        self.session = session or Session()
        self.p = params or Params()
        self._slang_mem: Dict[str, str] = {}      # taught words when there is no persistent user model
        self._index_graph()

    # ------------------------------------------------------------------ setup
    def _index_graph(self) -> None:
        g = self.g
        self.alias_index: Dict[str, List[Tuple[Tuple[str, ...], List[str]]]] = {}
        for n in g.of_type("Alias"):
            toks = tuple(n.props["tokens"])
            cids = [e.dst[2:] for e in g.out(n.id, "EVOKES")]
            self.alias_index.setdefault(toks[0], []).append((toks, cids))
        self.concept_kind = {n.id[2:]: n.props["kind"] for n in g.of_type("Concept")}
        self.implies: Dict[str, List[Tuple[str, float]]] = {}
        for n in g.of_type("Concept"):
            for e in g.out(n.id, "IMPLIES"):
                self.implies.setdefault(n.id[2:], []).append((e.dst[2:], e.weight))
        self.defaults = []
        for r in g.of_type("Rule"):
            self.defaults.append((
                [e.dst[2:] for e in g.out(r.id, "IF")],
                [e.dst[2:] for e in g.out(r.id, "UNLESS")],
                [(e.dst[2:], e.weight) for e in g.out(r.id, "THEN")][0]))
        self.senses = {}
        for s in g.of_type("SenseRule"):
            self.senses[s.props["word"]] = (g.out(s.id, "VERB_SENSE")[0].dst[2:], g.out(s.id, "NOUN_SENSE")[0].dst[2:])
        self.entities: Dict[str, str] = {}
        for n in g.of_type("Entity"):
            self.entities[n.props["name"]] = n.props["kind"]
        self.idf = g.nodes["meta:idf"].props["idf"]
        self.commands: Dict[str, dict] = {}
        for n in g.of_type("Command"):
            frames: Dict[int, dict] = {}
            for e in g.out(n.id):
                if e.rel in ("REQUIRES", "ANY_OF", "FORBIDS"):
                    f = frames.setdefault(e.props["frame"], {"req": [], "any": [], "forb": [], "w": 1.0})
                    f["w"] = min(f["w"], e.props.get("fw", 1.0))
                    f[{"REQUIRES": "req", "ANY_OF": "any", "FORBIDS": "forb"}[e.rel]].append(e.dst[2:])
            concepts = {c for f in frames.values() for k in ("req", "any") for c in f[k]}
            accepts = {e.dst[2:] for e in g.out(n.id, "ACCEPTS")}
            supports = [e.dst[2:] for e in g.out(n.id, "SUPPORTED_BY")]
            self.commands[n.props["name"]] = {
                "frames": list(frames.values()),
                "fset": frozenset(c for f in frames.values() for k in ("req", "any", "forb") for c in f[k]),
                "concepts": concepts | accepts | ({"TARGET_NAME"} if n.props["slots"] else set()),
                "supports": supports, **n.props}

    @property
    def effects(self) -> Dict[str, str]:
        return {k: v.get("effect", "read") for k, v in self.commands.items()}

    def _fuzzy_vocab(self) -> Dict[str, List[str]]:
        v = getattr(self, "_fv", None)
        if v is None:
            words = set()
            for first, entries in self.alias_index.items():       # EVERY word of every alias, not just the first
                words.add(first)
                for atoks, _ in entries:
                    words.update(atoks)
            words = {w for w in words if len(w) >= 5 and w.isalpha()}
            v = {}
            for w in words:
                v.setdefault(w[0], []).append(w)
            self._fv = v                      # built once, read-only afterwards (safe to share between threads)
        return v

    def _correct(self, tok: str) -> Optional[str]:
        """A typo'd word -> the ONE vocabulary word it is closest to, or None. Conservative on purpose."""
        if (len(tok) < 5 or not tok.isalpha() or tok in self.alias_index or tok in STOPWORDS or tok in LIGHT
                or tok in DETERMINERS or tok in ext.FILLER or tok in ext.COURTESY_WORDS or tok in ext.NONVALUE_WORDS
                or tok in ext.PARTICLES or tok in ext.TIME_LIKE):
            return None                  # real words the system already knows are never "typos"
        if any(v in self.alias_index for v in variants(tok)):
            return None
        cap = 1 if len(tok) < 9 else 2
        best, tie = None, False
        for cand in self._fuzzy_vocab().get(tok[0], ()):
            d = edit_distance(tok, cand, cap)
            if d <= cap:
                if best is None or d < best[0]:
                    best, tie = (d, cand), False
                elif d == best[0]:
                    tie = True
        return None if (best is None or tie) else best[1]

    # ------------------------------------------------------------- activation
    def _activate(self, feats: Features, tr: Trace):
        toks = feats.tokens
        qv = [variants(t) for t in toks]
        for i, t in enumerate(toks):
            if i not in feats.slot_tokens:
                c = self._correct(t)
                if c:
                    qv[i] = qv[i] + variants(c)
                    tr.fuzzy[i] = (t, c)
        act: Dict[str, float] = {}
        spans: Dict[str, Set[int]] = {}

        def fire(cid: str, w: float, idxs, why: str) -> None:
            if w > act.get(cid, 0.0):
                act[cid] = w
                tr.activations[cid] = (w, why)
            spans.setdefault(cid, set()).update(idxs)

        for i in range(len(toks)):
            for v in qv[i]:
                for atoks, cids in self.alias_index.get(v, ()):
                    L = len(atoks)
                    if i + L > len(toks):
                        continue
                    if all(atoks[j] in qv[i + j] for j in range(L)):
                        for cid in cids:
                            gate = ext.ALIAS_GATES.get((cid, " ".join(atoks)))
                            if gate and not (gate["needs"] & set(toks)):
                                cid = gate["else"]      # e.g. a bare "where am i" is geographic
                            fire(cid, 1.0, range(i, i + L), f"'{' '.join(toks[i:i + L])}'")
        if tr.fuzzy:
            for cid, idxs in spans.items():
                if idxs and idxs <= set(tr.fuzzy):
                    act[cid] = act[cid] * 0.92
                    tr.inferred.append(f"{cid}: read '{tr.fuzzy[min(idxs)][0]}' as '{tr.fuzzy[min(idxs)][1]}' (typo)")
        # the word after "called"/"named" is a name value, not vocabulary
        tr.name_values = {i + 1 for i in spans.get("TARGET_NAME", ()) if i + 1 < len(toks)}
        # slot-like values
        for i, kind in feats.slot_kinds.items():
            if kind == "file" and i in feats.exe_idx:
                fire("ENTITY_APP", 1.0, [i], "a program file (.exe)")
            elif kind == "file":
                fire("OBJECT_FILE", 1.0, [i], "a file name")
            elif kind == "url":
                fire("OBJECT_URL", 1.0, [i], "a url")
            elif kind == "path":
                fire("OBJECT_FILE_OR_FOLDER", 0.6, [i], "a path")
        # entities (apps/processes the graph or the user knows by name)
        if self.user:
            known = set(self.user.entities("app"))
            for i, t in enumerate(toks):
                if t in known and i not in feats.slot_tokens:
                    fire("ENTITY_APP", 1.0, [i], f"an app you use: '{t}'")
        if toks and toks[0] in {"what", "whats", "which"}:
            fire("CONTEXT_WH_QUESTION", 1.0, [0], "a what/which question")
        # the request's own first word, after any courtesy/modal opening ("would you TYPE ...", "hey toki, TYPE ...")
        head = next((i for i, t in enumerate(toks) if t not in MODALS and t not in ext.OPENING_FILLER), None)
        if head is not None and toks[head] in ext.FIRST_TOKEN_VERBS:
            fire(ext.FIRST_TOKEN_VERBS[toks[head]], 1.0, [head], f"'{toks[head]}' opens the request")
        if "what" in toks or "whats" in toks:
            for i, t in enumerate(toks):
                cid = ext.QUESTION_NOUN_SENSES.get(t)
                if cid and not any(f in act for f in ("OBJECT_FILE", "OBJECT_FOLDER", "OBJECT_FILE_OR_FOLDER")):
                    fire(cid, 1.0, [i], f"'{t}' in a what-question means the clipboard")
                    if "ACTION_COPY" in act:
                        act["ACTION_COPY"] = 0.3
                        tr.inferred.append(f"'{t}' read as a noun (clipboard), not a copy request")
        # "start chrome": these verbs mean "launch" only before a known app
        for i, t in enumerate(toks):
            cid = ext.ENTITY_VERBS.get(t)
            if cid and any(j in spans.get("ENTITY_APP", ()) for j in (i + 1, i + 2)):
                fire(cid, 1.0, [i], f"'{t}' before a known app")
        # verb/noun senses decided from position
        for i, t in enumerate(toks):
            key = next((v for v in qv[i] if v in self.senses), None)
            if key is not None:
                verb, noun = self.senses[key]
                opening = all(x in MODALS or x in ext.OPENING_FILLER for x in toks[:i])
                nxt = toks[i + 1] if i + 1 < len(toks) else ""
                is_verb = opening and (nxt in DETERMINERS or (i + 1) in feats.slot_tokens)
                loser = noun if is_verb else verb
                if spans.get(loser) == {i}:
                    act.pop(loser, None); spans.pop(loser, None); tr.activations.pop(loser, None)
                tr.inferred.append(f"'{t}' read as {'verb' if is_verb else 'noun'} -> {verb if is_verb else noun}")
        # "i need an empty file": 'a new/blank/empty/fresh' + a file/folder noun asks for one to be made
        if (any(act.get(c, 0) >= 0.5 for c in ("OBJECT_FILE", "OBJECT_FOLDER"))
                and not any(act.get(c, 0) >= 0.5 for c in ext.CREATE_BLOCKERS)):
            for i, t in enumerate(toks):
                if t in ext.INDEFINITE_NEW_MODS and i > 0 and toks[i - 1] in {"a", "an"} and i + 1 < len(toks):
                    fire("ACTION_CREATE", 0.95, [i], f"'{toks[i - 1]} {t} ...' asks for a new one")
                    tr.inferred.append(f"'{toks[i - 1]} {t}' + a file/folder noun -> create")
                    break
        # "is there a new folder?": an existence question; every action word in it is describing, not asking
        if any(toks[:2] == o for o in ext.EXISTENCE_OPENERS):
            for cid in list(act):
                if self.concept_kind.get(cid) == "ACTION" and act[cid] > 0:
                    act[cid] = 0.0
            tr.inferred.append("an existence question ('is there ...'): action words are not requests here")
        # argument evidence ----------------------------------------------------------------------
        has_dims = any(re.fullmatch(r"\d+x\d+", t) for t in toks) or any(
            toks[i] == "slotnum" and toks[i + 1] in ("by", "x") and toks[i + 2] == "slotnum" for i in range(len(toks) - 2))
        if ((has_dims or feats.has_percent) and "ACTION_RESIZE" not in act
                and any(act.get(c, 0) >= 0.5 for c in ("OBJECT_IMAGE", "OBJECT_FILE_OR_FOLDER"))
                and not any(act.get(c, 0) >= 0.5 for c in ("OBJECT_VOLUME", "OBJECT_BRIGHTNESS"))):
            kind = "a width x height" if has_dims else "a percentage"
            fire("ACTION_RESIZE", 0.9, [i for i, t in enumerate(toks) if t == "slotnum" or "x" in t and t[0].isdigit()] or [0],
                 f"{kind} next to an image means resize")
            tr.inferred.append(f"{kind} + an image -> resize")
        if (act.get("OBJECT_PROCESS", 0) >= 0.5 and "OBJECT_CPU_USAGE" not in act
                and not (ext.NOT_CPU_RANKING & set(toks))
                and any(t in ext.RANK_WORDS and (
                    (i + 1 < len(toks) and toks[i + 1] == "slotnum") or (i + 1 < len(toks) and toks[i + 1] in ("processes", "process", "programs", "apps")))
                    for i, t in enumerate(toks))):
            fire("OBJECT_CPU_USAGE", 0.85, [i for i, t in enumerate(toks) if t in ext.RANK_WORDS][:1],
                 "'top N processes' ranks by cpu")
            tr.inferred.append("a ranking of processes with no other resource named -> cpu")
        # "put hello there on my clipboard": a placing verb opening the request + the clipboard = set it
        if (act.get("OBJECT_CLIPBOARD", 0) >= 0.5 and "ACTION_SET_CLIPBOARD" not in act
                and not any(act.get(c, 0) >= 0.5 for c in ext.CLIPBOARD_SETTER_BLOCKERS)):
            head = next((i for i, t in enumerate(toks) if t not in MODALS and t not in ext.OPENING_FILLER), None)
            if head is not None and toks[head] in ext.CLIPBOARD_SETTER_VERBS:
                fire("ACTION_SET_CLIPBOARD", 0.9, [head], f"'{toks[head]}' + the clipboard means set it")
        # "write me a poem": prose is written back in chat unless a file is asked for
        prose = [i for i in spans.get("OBJECT_CODE", ()) if toks[i] in ext.PROSE_NEEDS_FILE_CUE]
        if (prose and spans.get("OBJECT_CODE", set()) <= set(prose) and "OBJECT_FILE" not in act
                and not (ext.FILE_CUE_WORDS & set(toks))):
            act["OBJECT_CODE"] = 0.0
            tr.inferred.append(f"'{toks[prose[0]]}' with no file cue is written back in chat, not saved")
        # "list every RUNNING process": a participle straight before a noun is an adjective, not a request
        obj_idx = set()
        for cid in act:
            if self.concept_kind.get(cid) == "OBJECT" and act[cid] > 0:
                obj_idx |= spans.get(cid, set())
        for cid in list(act):
            if self.concept_kind.get(cid) != "ACTION":
                continue
            idxs = spans.get(cid, set())
            if len(idxs) == 1:
                i = next(iter(idxs))
                if toks[i] in ext.ADJECTIVAL_PARTICIPLES and (i + 1) in obj_idx:
                    act[cid] = 0.0
                    tr.inferred.append(f"'{toks[i]}' is an adjective before a noun here, not a command")
        # argument-region shielding: words inside a NAME are not commands ("rename x to old COPY",
        # "make a folder called delete me"). A name starts after called/named/titled, or after the "to/as"
        # of a rename, and runs to the next marker or conjunction.
        shield: Set[int] = set()
        def _region(start: int) -> None:
            j = start
            while j < len(toks) and toks[j] in DETERMINERS:
                j += 1
            k = j
            while k < len(toks) and k - j < 5 and toks[k] not in {"in", "inside", "under", "within", "from", "on", "for",
                                                                    "then", "and", "with", "at"} and not (
                    k in feats.slot_tokens):
                k += 1
            shield.update(range(j, k))
        for i, t in enumerate(toks):
            if t in ("called", "named", "titled"):
                _region(i + 1)
        if act.get("ACTION_RENAME", 0) >= 0.5:
            r_end = max(spans.get("ACTION_RENAME", {-1}))
            for i in range(r_end + 1, len(toks)):
                if toks[i] in ("to", "as", "into"):
                    _region(i + 1)
                    break
        tr.shield = shield
        if shield:
            for cid in list(act):
                idxs = spans.get(cid, set())
                if idxs and idxs <= shield and self.concept_kind.get(cid) in ("ACTION", "OBJECT") and cid != "OBJECT_FILE":
                    act[cid] = 0.0
                    tr.inferred.append(f"{cid} ignored: it is inside a name")
        # "is notepad running" / "check if spotify is open" ask about a STATE;
        # they do not request the action. Demote action words used as states.
        yn = bool(toks) and toks[0] in {"is", "are", "does", "do", "was", "did"}
        for cid in list(act):
            if self.concept_kind.get(cid) != "ACTION":
                continue
            for i in spans.get(cid, ()):
                if (i - 1) in spans.get(cid, ()):
                    continue        # inside a multi-word alias ("what IS IN"): its own words are not a state
                t = toks[i]
                after_cop = i > 0 and toks[i - 1] in {"is", "are", "was", "been"}
                after_ent = (i > 1 and toks[i - 2] in {"is", "are", "if", "whether"}
                             and any((i - 1) in spans.get(e, ()) for e in ("ENTITY_APP", "ENTITY_SERVICE")))
                participle = yn and (t.endswith("ing") or t.endswith("ed"))
                # "when was notes.txt created": a passive -ed after was/were in a wh-question is a state
                participle = participle or (toks[0] in {"when", "what", "which", "who"} and t.endswith("ed")
                                            and any(x in {"was", "were"} for x in toks[:i]))
                if after_cop or after_ent or participle:
                    act[cid] = 0.0
                    fire("CONTEXT_STATE_QUERY", 1.0, [i], f"'{t}' read as a state, not a request")
                    tr.inferred.append(f"'{t}' is a state here, not a command")
        # "put all the pdfs in a folder": a plural format word is a group of files, not a conversion
        suppressed: Dict[str, Set[str]] = {}
        for src, rule in ext.PLURAL_REINTERPRET.items():
            idxs = spans.get(src, set())
            coordinated = len(idxs) >= 2 and any(toks[j] in ("and", "or") for j in range(min(idxs), max(idxs)))
            before_files = len(idxs) == 1 and max(idxs) + 1 < len(toks) and toks[max(idxs) + 1] in ("files", "documents")
            if idxs and act.get(src, 0) > 0 and (all(toks[i].endswith("s") for i in idxs) or coordinated or before_files):
                fire(rule["as"], act[src], idxs, f"plural '{toks[min(idxs)]}' names a group of files")
                for extra in rule.get("also", ()):
                    fire(extra, 0.9, idxs, f"plural '{toks[min(idxs)]}' means files")
                suppressed[src] = set(rule["suppress"])
                tr.inferred.append(f"plural {src} read as a group of files ({rule['as']}), not a conversion")
        # implications, to a small fixed point
        for _ in range(2):
            for src in list(act):
                for dst, w in self.implies.get(src, ()):
                    if dst in suppressed.get(src, ()):
                        continue
                    if act[src] * w > act.get(dst, 0.0):
                        fire(dst, act[src] * w, spans.get(src, ()), f"implied by {src}")
                        tr.inferred.append(f"{src} implies {dst}")
        for if_, unless, (then, w) in self.defaults:
            if all(act.get(c, 0) >= 0.5 for c in if_) and not any(act.get(c, 0) >= 0.5 for c in unless):
                if w > act.get(then, 0.0):
                    fire(then, w, set().union(*(spans.get(c, set()) for c in if_)), f"default for {'+'.join(if_)}")
                    tr.inferred.append(f"default: {'+'.join(if_)} without {'/'.join(unless)} -> {then}")
        # negation: a negated action must not dispatch
        negated = False
        for cid in list(act):
            if self.concept_kind.get(cid) == "ACTION" and spans.get(cid, set()) & feats.negated_at:
                tr.negated.append(f"{cid} is negated")
                act[cid] = 0.0
                negated = True
        # "do not PUT the clipboard in a file": a light verb has no ACTION concept to negate, but if the request's
        # own head word is inside a negation, the whole request is refused
        head_i = next((i for i, t in enumerate(toks) if t not in MODALS and t not in ext.OPENING_FILLER), None)
        if head_i is not None and head_i in feats.negated_at and any(x in toks[:head_i] for x in ("not", "dont", "never", "no", "cant", "wont")):
            tr.negated.append(f"'{toks[head_i]}' is negated")
            negated = True
        return act, spans, negated

    # ---------------------------------------------------------------- scoring
    def _frame_fit(self, cmd: dict, act: Dict[str, float]) -> Tuple[float, Optional[str]]:
        best, veto = 0.0, None
        for f in cmd["frames"]:
            bad = [c for c in f["forb"] if act.get(c, 0) >= 0.5]
            if bad:
                veto = veto or f"conflicts with {bad[0]}"
                continue
            R = (sum(act.get(c, 0) for c in f["req"]) / len(f["req"])) ** 2 if f["req"] else None
            O = max(act.get(c, 0) for c in f["any"]) if f["any"] else None
            if R is None and O is None:
                continue
            fit = (O if R is None else (R if O is None else R * (0.4 + 0.6 * O))) * f["w"]
            best = max(best, fit)
        return best, (veto if best == 0.0 else None)

    def _lex(self, feats: Features) -> Tuple[Dict[str, float], Dict[str, float]]:
        words = [t for i, t in enumerate(feats.tokens) if t not in STOPWORDS and i not in feats.slot_tokens]
        q: Dict[str, float] = {}
        for w in words:
            for v in variants(w):
                if v in self.idf:
                    q[v] = max(q.get(v, 0), self.idf[v]); break
        for w in _expand_synonyms(set(words)):
            if w in self.idf and w not in q:
                q[w] = 0.8 * self.idf[w]
        norm = math.sqrt(sum(v * v for v in q.values())) or 1.0
        return {w: v / norm for w, v in q.items()}, self.idf

    def interpret(self, text: str) -> Interpretation:
        if len(text) > ext.MAX_INPUT_CHARS:             # never let a huge string near a regex (a 40 KB "x." took 1.2 s)
            tr = Trace(text=text[:80] + "...", tokens=[])
            tr.decision, tr.reason = "miss", f"message longer than {ext.MAX_INPUT_CHARS} characters"
            return Interpretation("miss", None, [], None, tr)
        feats = extract(text)
        if feats.tokens and feats.tokens[0] in ("whas", "wat", "wht", "whta", "wats", "whts", "hwo", "hows", "whre", "wher", "whn"):
            fix = {"whas": "whats", "wat": "what", "wht": "what", "whta": "what", "wats": "whats", "whts": "whats",
                   "hwo": "how", "whre": "where", "wher": "where", "whn": "when"}.get(feats.tokens[0])
            if fix:
                feats.tokens[0] = fix
        tr = Trace(text=text, tokens=feats.tokens)
        if not feats.tokens:
            tr.decision, tr.reason = "miss", "empty message"
            return Interpretation("miss", None, [], None, tr)
        # "Exits from process...", "prints full path", "deletes the file": a third-person verb DESCRIBES, it does not order
        hd = next((i for i, t in enumerate(feats.tokens) if t not in MODALS and t not in ext.OPENING_FILLER), None)
        if hd is not None and len(feats.tokens) > 1:
            t0 = feats.tokens[hd]
            base = t0[:-2] if t0.endswith("es") and t0[:-2] in self.alias_index else t0[:-1]
            if (t0.endswith("s") and len(t0) > 3 and t0 not in ext.S_ENDING_BASE_VERBS and t0 not in self.alias_index
                    and base in self.alias_index
                    and any(self.concept_kind.get(c) == "ACTION" for _, cs in self.alias_index[base] for c in cs)):
                feats.declarative = True
        act, spans, negated = self._activate(feats, tr)
        tr.spans, tr.act, tr.feats = spans, act, feats          # the trace keeps what the user actually typed
        if tr.fuzzy:                                            # scoring sees the typo-corrected words
            feats = copy.copy(feats)
            feats.tokens = [tr.fuzzy[i][1] if i in tr.fuzzy else t for i, t in enumerate(feats.tokens)]
        qvec, _ = self._lex(feats)
        content = [i for i in feats.content_idx()
                   if feats.tokens[i] not in LIGHT and feats.tokens[i] not in ext.FILLER]
        prev = self.user.last_intent() if self.user else None

        cands: List[Candidate] = []
        active = {k for k, v in act.items() if v > 0}
        for name, cmd in self.commands.items():
            if cmd["fset"].isdisjoint(active) and not any(k in cmd["vec"] for k in qvec):
                continue          # no frame concept active and no shared word: frame 0, lex 0, no veto possible
            c = Candidate(name)
            frame, veto = self._frame_fit(cmd, act)
            if veto:
                c.veto = veto
                cands.append(c)
                continue
            vec = cmd["vec"]
            c.lex = sum(w * vec.get(k, 0.0) for k, w in qvec.items())
            if frame > 0 and cmd["supports"]:
                frame = min(1.2, frame + 0.1 * sum(1 for x in cmd["supports"] if act.get(x, 0) >= 0.5))
            c.frame = frame
            if frame == 0.0 and c.lex == 0.0:
                continue
            explained_w, total = 0.0, 0
            frame_spans: Set[int] = set()
            for cid in cmd["concepts"]:
                frame_spans |= spans.get(cid, set())
            for i in content:
                total += 1
                t = feats.tokens[i]
                if (i in frame_spans or any(v in vec for v in variants(t))
                        or (i in tr.name_values and cmd["slots"])
                        or (i in tr.shield and cmd["slots"])):
                    explained_w += 1
                else:
                    c.unexplained.append(t)
                    if t in ext.INTENT_ABSORB.get(name, ()) or (i in feats.slot_tokens and name in ext.INTENT_ABSORB):
                        explained_w += 1.0
                    elif name in ext.PLACE_ABSORB and any(m in feats.tokens[:i] for m in ("in", "at", "for")):
                        explained_w += 1.0          # "what time is it in DALLAS": a place argument, flagged by slots.py
                    else:
                        explained_w += 1.0 if name in ext.FREE_TEXT else (self.p.slot_absorb if cmd["slots"] else 0.0)
            c.cover = explained_w / total if total else 1.0
            k = 1 if cmd["slots"] else 2
            factor = self.p.cover_floor + (1 - self.p.cover_floor) * (c.cover ** k)
            base = (self.p.w_frame * frame + self.p.w_lex * c.lex) if frame > 0 else self.p.lex_only_weight * c.lex
            c.score = base * factor
            if self.user:
                aff = sum(self.user.word_affinity(feats.tokens[i], name) for i in content)
                bonus = max(-self.p.user_cap, min(self.p.user_cap, aff * self.p.user_scale))
                bonus += min(0.03, 0.1 * self.user.sequence_prior(prev, name))
                if bonus > 0 and cmd["effect"] not in ext.LEARNABLE_EFFECTS:
                    bonus = 0.0          # invariant: the overlay never promotes a risky command
                c.user = bonus
                c.score += bonus
            cands.append(c)
        live = sorted([c for c in cands if not c.veto and c.score > 0], key=lambda c: -c.score)
        tr.candidates = live + [c for c in cands if c.veto]
        ranked = [(c.intent, round(c.score, 3)) for c in live]
        unknown = sorted({t for i, t in enumerate(feats.tokens)
                          if i in content and not any(i in s for s in spans.values())})

        def done(status, intent, question, reason):
            tr.decision, tr.reason = status, reason
            refs = {}
            if intent and feats.deictic and self.commands[intent]["slots"]:
                ref = self.session.resolve()
                if ref:
                    refs["path"] = ref
            return Interpretation(status, intent, ranked[:3], question, tr, unknown, refs)

        if negated:
            return done("miss", None, None, "an action in the message is negated")
        if feats.declarative:
            return done("miss", None, None, "a statement, not a request")
        if feats.definitional:
            return done("miss", None, None, "a request for an explanation, not an action")
        if feats.deliberative:
            return done("miss", None, None, "a question about whether to act, not an order")
        if tr.fuzzy and live and self.effects.get(live[0].intent, "read") in ("destructive", "modify") \
                and live[0].score >= self.p.theta_ask:
            verb_idx = set()
            for cid, idxs in tr.spans.items():
                # a modifying command is stopped by a guessed VERB; a destructive one by ANY guessed word it relied on
                if tr.act.get(cid, 0) > 0 and (cid.startswith("ACTION_") or self.effects.get(live[0].intent) == "destructive"):
                    verb_idx |= idxs
            guessed = [tr.fuzzy[i] for i in sorted(verb_idx & set(tr.fuzzy))]
            if guessed:
                return done("ask", None, f"Did you mean '{guessed[0][1]}' (you typed '{guessed[0][0]}')? {self._desc(live[0].intent)}",
                            "the verb was a typo-guess and this command changes things")
        if live and self.effects.get(live[0].intent) == "destructive" and len(feats.tokens) > ext.MAX_DESTRUCTIVE_TOKENS \
                and live[0].score >= self.p.theta_ask:
            return done("ask", None, f"That is a long request. Which exact item should I {live[0].intent.split('_')[0].lower()}?",
                        "a destructive command inside a long description is not run on a guess")
        if feats.permission and live and self.effects.get(live[0].intent, "read") != "read" and live[0].score >= self.p.theta_ask:
            return done("ask", None, f"Do you want me to do it now: {self._desc(live[0].intent)}?",
                        "'can i ...' is a question or a polite request; writes are never run on a guess")
        if feats.howto and live and live[0].score >= self.p.theta_ask:
            return done("ask", None, f"That sounds like a how-to question. Do you want me to actually do it: {self._desc(live[0].intent)}?",
                        "how-to questions are never run without asking")
        if not live:
            return done("miss", None, None, "nothing in the graph matches")
        top = live[0]
        need = ext.NEEDS_ENTITY.get(top.intent)
        if need and act.get(need, 0) < 0.5:
            tgt = " ".join(top.unexplained) or "that"
            return done("ask", None, f"Is '{tgt}' an app you want me to open?",
                        f"{top.intent} needs a known app name and '{tgt}' is not one yet")
        second = live[1] if len(live) > 1 else None
        gap = top.score - (second.score if second else 0.0)
        if top.score >= self.p.theta_dispatch and gap >= self.p.margin:
            return done("dispatch", top.intent, None, f"{top.intent} wins {top.score:.2f}, clear by {gap:.2f}")
        # the structural shortcuts must be earned by the graph itself, never by learned habit
        bgap = (top.score - top.user) - ((second.score - second.user) if second else 0.0)
        if (top.score - top.user) >= self.p.theta_dominant and bgap >= self.p.dominant_gap and top.frame >= 0.6 and top.cover >= 0.75:
            return done("dispatch", top.intent, None,
                        f"{top.intent} is far ahead of everything else (gap {bgap:.2f})")
        if ((top.score - top.user) >= self.p.theta_struct and top.frame >= 0.95 and top.cover >= 0.9
                and bgap >= self.p.struct_gap):
            return done("dispatch", top.intent, None,
                        f"{top.intent}: frame fully satisfied, explains the whole message, clear by {bgap:.2f}")
        if second and second.score >= self.p.theta_ask and top.score >= self.p.theta_ask and gap < self.p.margin:
            q = (f"Did you mean: {self._desc(top.intent)} -- or: {self._desc(second.intent)}?")
            return done("ask", None, q, f"{top.intent} and {second.intent} are too close ({gap:.2f})")
        if top.score >= self.p.theta_ask:
            q = f"Do you want me to: {self._desc(top.intent)}?"
            return done("ask", None, q, f"{top.intent} plausible ({top.score:.2f}) but below the dispatch bar")
        return done("miss", None, None, f"best candidate {top.intent} only {top.score:.2f}")

    def _desc(self, intent: str) -> str:
        d = self.commands[intent]["description"]
        return d[0].lower() + d[1:]

    # --------------------------------------------------------------- taught slang
    # "when I say nuke I mean delete" -> the word is replaced by its meaning BEFORE interpretation, so every
    # downstream rule (frames, vetoes, argument extraction, confirmation of destructive commands) still applies.
    _TEACH = [
        re.compile(r"^(?:please\s+)?(?:when|if|whenever)\s+i\s+(?:say|type|write)\s+[\"']?([a-z][a-z']{1,19})[\"']?[,]?\s+"
                   r"(?:i\s+(?:mean|want)|it\s+means|that\s+means|do)\s+(?:to\s+)?(.+?)[.!]*$", re.I),
        re.compile(r"^(?:from\s+now\s+on[, ]+)?(?:by\s+)?[\"']?([a-z][a-z']{1,19})[\"']?\s+(?:means|i\s+mean)\s+(?:to\s+)?(.+?)[.!]*$", re.I),
        re.compile(r"^(?:please\s+)?(?:remember|learn)\s+(?:that\s+)?[\"']?([a-z][a-z']{1,19})[\"']?\s+(?:means|=)\s+(?:to\s+)?(.+?)[.!]*$", re.I),
    ]
    _SLANG_WORD = re.compile(r"(?<![\w./\\@-])[A-Za-z][A-Za-z']*(?!\.\w|[\w/\\@-])")

    def _slang_of(self, word: str) -> Optional[str]:
        w = word.lower()
        if self.user:
            r = self.user.resolve_alias(w)
            return r[1] if r and r[0] == "slang" else None
        return self._slang_mem.get(w)

    def taught_slang(self) -> Dict[str, str]:
        return self.user.slang() if self.user else dict(self._slang_mem)

    def parse_teaching(self, text: str) -> Optional[Tuple[str, str, Optional[str]]]:
        """(word, meaning, None) for a valid lesson, (word, meaning, why-not) for a refused one, None if the
        message is not a lesson at all."""
        t = text.strip().strip("\"'")
        for rx in self._TEACH:
            m = rx.match(t)
            if not m:
                continue
            nick, meaning = m.group(1).lower(), m.group(2).strip(" \"'")
            words = meaning.split()
            if not words or len(words) > 8:
                return None
            if nick in self.alias_index or nick in LIGHT or nick in ext.FILLER or nick in STOPWORDS or nick in MODALS:
                return nick, meaning, f"I already understand '{nick}', so I won't redefine it."
            if re.search(r"\b" + re.escape(nick) + r"\b", meaning, re.I):
                return nick, meaning, f"'{nick}' can't be defined in terms of itself."
            r = self.interpret(self.expand_slang(meaning)[0])
            toks = re.findall(r"[a-z']+", meaning.lower())
            has_action = any(self.concept_kind.get(c) == "ACTION" for t in toks[:1] for _, cs in self.alias_index.get(t, []) for c in cs)
            if r.status not in ("dispatch", "ask") and not has_action:
                return nick, meaning, f"I don't understand '{meaning}' as a command yet, so I can't teach '{nick}' to mean it."
            return nick, meaning, None
        return None

    def teach(self, nick: str, meaning: str) -> None:
        if self.user:
            self.user.set_alias(nick, "slang", meaning)
        else:
            self._slang_mem[nick.lower()] = meaning

    def forget(self, nick: str) -> bool:
        if self.user:
            return self.user.delete_alias(nick)
        return self._slang_mem.pop(nick.lower(), None) is not None

    def expand_slang(self, text: str) -> Tuple[str, List[Tuple[str, str]]]:
        """Replace taught words (outside quotes and file names) with their meaning. Returns (text, applied)."""
        if not (self._slang_mem or self.user):
            return text, []
        applied: List[Tuple[str, str]] = []

        def sub(m):
            e = self._slang_of(m.group(0))
            if e:
                applied.append((m.group(0).lower(), e))
                return e
            return m.group(0)
        parts = re.split(r"(\"[^\"]*\"|(?<!\w)'[^']+'(?!\w))", text)
        out = "".join(p if i % 2 else self._SLANG_WORD.sub(sub, p) for i, p in enumerate(parts))
        return out, applied

    # --------------------------------------------------------------- learning
    def learn(self, interp: Interpretation, chosen: str, outcome: str = "confirmed") -> None:
        """Feed an explicit signal back into the personal overlay.
        outcome: "confirmed" (picked in a clarifying question), "accepted"
        (dispatched and not undone) or "rejected" (the user said no / undid it)."""
        if not self.user:
            return
        feats = extract(interp.trace.text)
        words = [feats.tokens[i] for i in feats.content_idx()
                 if feats.tokens[i] not in LIGHT and feats.tokens[i] not in ext.FILLER]
        if outcome == "rejected":
            self.user.add_evidence(words, chosen, -1.0)
        else:
            self.user.add_evidence(words, chosen, 1.0 if outcome == "confirmed" else 0.5)
            for name, _ in interp.candidates:
                if name != chosen and interp.status == "ask":
                    self.user.add_evidence(words, name, -0.5)
            self.user.record_sequence(self.user.last_intent(), chosen)
        need = ext.NEEDS_ENTITY.get(chosen)
        if need and outcome != "rejected":
            for c in interp.trace.candidates:
                if c.intent == chosen:
                    for w in c.unexplained:
                        self.user.touch_entity("app", w)
        self.user.record_episode(interp.trace.text, chosen, outcome)
