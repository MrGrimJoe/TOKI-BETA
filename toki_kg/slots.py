"""
slots.py -- argument ("slot") filling by reasoning over the graph's own activation.

Pipeline for one message and one decided intent:
  1. parse      tokens keep their ORIGINAL case; files, urls, paths, quotes and numbers keep their
                real values (text.py throws them away after tokenising).
  2. mentions   typed things in the message: FILE PATH URL QUOTED NUM KNOWN FOLDER NAME EXT APP
                SERVICE DEICTIC BARE, each with the marker word that introduced it ("to", "from",
                "called" ...).  Tokens the graph already explained (verbs, object nouns) are never
                mistaken for values.
  3. assign     the schema (slot_schema.py) says which kinds each argument accepts and which markers
                favour or forbid it. A joint solver picks the best one-to-one assignment, so
                "move A to B" and "to B move A" agree and "from"/"to" are respected.
  4. extract    free-text arguments (a search query, text to type, a city, a count ...) have
                dedicated extractors that stop at the right boundary.
  5. reason     inherit a missing file extension on rename, reject dest == source, require at least
                one resize dimension, normalise formats, and turn missing REQUIRED arguments into a
                specific question instead of a guess.

Principle: a value is only ever taken from the message (or the discourse). Nothing is invented;
every SlotValue records where it came from.

Author: MrMIB
"""
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from .text import (STOPWORDS, LIGHT, clean_disfluency, extract, _RE_FILE, _RE_NUM, _RE_PATH, _RE_QUOTED, _RE_URL, _SUFFIXES)
from . import slot_schema as sc
from . import ontology_extension as ext

_STAGES = (("quoted", _RE_QUOTED), ("url", _RE_URL), ("path", _RE_PATH), ("file", _RE_FILE), ("num", _RE_NUM))
_MARKER_PAIRS = {("over", "to"): "over to", ("out", "of"): "out of", ("in", "to"): "in to"}
_CLICK_VERBS = {"click", "press", "tap", "hit", "select", "choose", "doubleclick", "rightclick",
                "double-click", "right-click"}
_TYPE_VERBS = {"type", "enter", "write", "input", "put", "key"}
_SEARCH_TRIGGERS = {"search", "google", "bing", "lookup", "look", "find"}
_WEB_FILLERS = {"web", "internet", "online", "for", "about", "up", "on", "google", "bing", "me", "please",
                "out", "it", "this", "that"}
_PRONOUNS = {"me", "us", "you", "it", "them", "him", "her", "myself", "this", "that", "these", "those", "something",
             "anything", "everything", "one"}
_CITY_NOISE = {"will", "ago", "would", "does", "did", "was", "were", "been", "from", "now", "like", "outside", "nice", "good", "bad", "going", "looking", "be", "just", "really", "very", "out", "there"}
_NO_CITY = {"here", "outside", "my", "the", "this", "that", "area", "location", "town", "there", "home"}
_PROC_NOISE = {"process", "processes", "running", "task", "tasks", "app", "application", "program", "exe",
               "to", "close", "closes", "finish", "finishes", "exit", "exits", "stop", "stops", "end", "ends",
               "quit", "when", "until", "is", "are", "still", "open", "up"}


# =============================================================================================
# data classes
# =============================================================================================
@dataclass
class Tok:
    i: int
    raw: str
    norm: str
    kind: Optional[str] = None       # quoted | url | path | file | num
    value: Optional[str] = None
    percent: bool = False


@dataclass
class Mention:
    kind: str
    lo: int
    hi: int                          # exclusive
    value: str
    raw: str = ""
    marker: Optional[str] = None
    hint: Optional[str] = None       # for DEICTIC: file | folder | item
    ordinal: int = 0


@dataclass
class SlotValue:
    slot: str
    value: Optional[str]             # None => a reference that still has to be resolved
    kind: str = ""
    source: str = "text"             # text | deictic | discourse:<step> | inferred
    why: str = ""
    ref: Optional[str] = None        # the pronoun, when value is pending
    hint: Optional[str] = None
    span: Tuple[int, int] = (0, 0)


@dataclass
class SlotResult:
    intent: str
    slots: Dict[str, SlotValue] = field(default_factory=dict)
    missing: List[str] = field(default_factory=list)
    question: Optional[str] = None
    notes: List[str] = field(default_factory=list)
    mentions: List[Mention] = field(default_factory=list)
    ambiguous: List[str] = field(default_factory=list)
    multi: Dict[str, List[str]] = field(default_factory=dict)   # several targets: "delete a.txt and b.docx"
    unsupported: List[str] = field(default_factory=list)     # extracted, but the handler cannot honour them
    risks: List[str] = field(default_factory=list)           # reasons to confirm before acting

    @property
    def complete(self) -> bool:
        return not self.missing

    def args(self) -> Dict[str, str]:
        """Flat string arguments, ready for a command template (pending references left out)."""
        return {k: v.value for k, v in self.slots.items() if v.value is not None}

    def pending(self) -> List[SlotValue]:
        return [v for v in self.slots.values() if v.value is None]

    def explain(self) -> str:
        out = [f"{self.intent}: " + (", ".join(f"{k}={v.value!r}<{v.source}>" for k, v in self.slots.items()) or "no arguments")]
        if self.missing:
            out.append(f"  missing: {', '.join(self.missing)} -> {self.question}")
        out += [f"  note: {n}" for n in self.notes]
        return "\n".join(out)


@dataclass
class Parsed:
    text: str
    toks: List[Tok]
    feats: object

    @property
    def T(self) -> List[str]:
        return [t.norm for t in self.toks]


# =============================================================================================
# 1. parsing
# =============================================================================================
def parse(text: str) -> Parsed:
    text = clean_disfluency(text)
    feats = extract(text)
    vals: Dict[str, List[str]] = {k: [] for k, _ in _STAGES}
    pct: List[bool] = []
    s = text
    for kind, pat in _STAGES:
        def repl(m, kind=kind):
            v = m.group(0)
            if kind == "quoted":
                v = v[1:-1]
            elif kind == "url":
                v = v.rstrip(".,;:!?)")
            elif kind == "path":
                v = v.rstrip(".,;:!?")
            vals[kind].append(v)
            if kind == "num":
                pct.append(m.string[m.end():m.end() + 9].lstrip().lower().startswith(("%", "percent")))
            return f" slot{kind} "
        s = pat.sub(repl, s)
    t = s.strip()
    for suf in _SUFFIXES:
        t = re.sub(re.escape(suf), " ", t, flags=re.I)
    t = t.replace("'", "").replace("\u2019", "").replace("\u2018", "")
    t = re.sub(r"[^\w\s{}\-]", " ", t)
    raw = t.split()
    if len(raw) != len(feats.tokens):
        raw = list(feats.tokens)
    toks, seen = [], {k: 0 for k in vals}
    for i, n in enumerate(feats.tokens):
        kind = feats.slot_kinds.get(i)
        tk = Tok(i, raw[i], n)
        if kind in vals and seen[kind] < len(vals[kind]):
            tk.kind, tk.value = kind, vals[kind][seen[kind]]
            if kind == "num":
                tk.percent = pct[seen[kind]] if seen[kind] < len(pct) else False
            seen[kind] += 1
        toks.append(tk)
    return Parsed(text, toks, feats)


def restore(p: Parsed, lo: int, hi: int) -> str:
    """The original-text substring covering tokens [lo, hi): keeps punctuation and case inside a
    free-text value ("hello, World!" rather than "hello World")."""
    parts = []
    for t in p.toks[lo:hi]:
        if t.kind:
            v = t.value or t.raw
            parts.append(r"[\"']?" + re.escape(v) + r"[\"']?")
        else:
            parts.append(re.escape(t.raw))
    if not parts:
        return ""
    m = re.search(r"[\W_]*?".join(parts) + r"(?:[!?]+)?", p.text, flags=re.I)
    out = m.group(0).strip() if m else " ".join(t.value or t.raw for t in p.toks[lo:hi])
    return re.sub(r"\s+", " ", out)


def trim_tail(p: Parsed, lo: int, hi: int) -> int:
    """Move `hi` left past trailing courtesy ("... please", "... for me", "... thank you")."""
    T = p.T
    moved = True
    while moved and hi > lo:
        moved = False
        for ph in ext.TAIL_PHRASES:
            L = len(ph)
            if hi - L >= lo and tuple(T[hi - L:hi]) == ph:
                hi -= L
                moved = True
                break
    return hi


def _join(p: Parsed, lo: int, hi: int) -> str:
    return restore(p, lo, trim_tail(p, lo, hi))


# =============================================================================================
# 2. mentions
# =============================================================================================
def _explained(trace) -> Set[int]:
    """Tokens a verb / object noun / context concept already accounts for."""
    out: Set[int] = set()
    for cid, idxs in trace.spans.items():
        if trace.act.get(cid, 0) <= 0:
            continue
        if cid.startswith(("ACTION_", "OBJECT_", "CONTEXT_", "MOD_", "OP_", "PREDICATE_", "TARGET_", "SIZE_", "LOUDNESS")):
            if cid in ("OBJECT_KNOWN_FOLDER", "OBJECT_FORMAT", "OBJECT_EXTENSION"):
                continue
            out |= set(idxs)
    return out


def _marker_before(p: Parsed, lo: int, explained: Set[int]) -> Optional[str]:
    T = p.T
    j = lo - 1
    hops = 0
    while j >= 0 and hops < 4:
        t = T[j]
        if p.toks[j].kind and p.toks[j].kind != "num" and hops:       # another value in between: no marker
            return None
        if j >= 1 and (T[j - 1], t) in _MARKER_PAIRS:
            return _MARKER_PAIRS[(T[j - 1], t)]
        if t in sc.ALL_MARKERS:
            return t
        if t in sc.DETERMINERS or t in {"folder", "directory", "file", "named", "called"} and t in sc.NAME_MARKERS:
            j -= 1; hops += 1
            continue
        if t in sc.DETERMINERS or t in {"file", "folder", "directory", "dir", "text", "new"}:
            j -= 1; hops += 1
            continue
        return None
    return None


def find_mentions(p: Parsed, trace) -> List[Mention]:
    T, R, n = p.T, [t.raw for t in p.toks], len(p.toks)
    explained = _explained(trace)
    spans = trace.spans
    used: Set[int] = set()
    ms: List[Mention] = []

    def add(kind, lo, hi, value, hint=None):
        ms.append(Mention(kind, lo, hi, value, restore(p, lo, hi) if kind in ("NAME", "BARE", "FOLDER") else value,
                          None, hint))
        used.update(range(lo, hi))

    ent_app = sorted(spans.get("ENTITY_APP", ()))
    ent_srv = sorted(spans.get("ENTITY_SERVICE", ()))
    known_idx = set(spans.get("OBJECT_KNOWN_FOLDER", ()))

    def eligible(i):       # could be (part of) a free value
        t = T[i]
        return (i not in used and i not in explained and not p.toks[i].kind and t not in STOPWORDS
                and t not in sc.ALL_MARKERS and t not in sc.DETERMINERS and t not in LIGHT
                and t not in ext.FILLER and t not in sc.SPAN_STOPS and t not in sc.DEICTIC_WORDS
                and t not in sc.FOLDER_WORDS and t not in sc.NUMBER_WORDS and t not in sc.TIME_WORDS
                and t not in ext.COURTESY_WORDS and t not in ext.PARTICLES and t not in ext.NONVALUE_WORDS)

    # --- literal values -------------------------------------------------------------------
    for tk in p.toks:
        if tk.kind == "file":
            add("FILE", tk.i, tk.i + 1, tk.value)
        elif tk.kind == "path":
            add("PATH", tk.i, tk.i + 1, tk.value)
        elif tk.kind == "url":
            add("URL", tk.i, tk.i + 1, tk.value)
        elif tk.kind == "quoted":
            add("QUOTED", tk.i, tk.i + 1, tk.value)
        elif tk.kind == "num":
            add("NUM", tk.i, tk.i + 1, tk.value)
    # --- spoken drives --------------------------------------------------------------------
    for i in range(n - 1):
        if T[i] in ("c", "d", "e") and T[i + 1] == "drive" and i not in used:
            add("PATH", i, i + 2, T[i].upper() + ":\\")
    # --- known folders (sense-aware: only where the graph read the word as a folder) ----------
    for i in range(n):
        if i in used:
            continue
        w = T[i]
        if w in sc.KNOWN_FOLDERS and (i in known_idx or w in ("desktop", "documents", "docs", "pics")):
            if w == "downloads" and i not in known_idx:
                continue
            j = i + 1
            if j < n and T[j] in sc.FOLDER_WORDS:
                j += 1
            add("KNOWN", i, j, sc.KNOWN_FOLDERS[w])
    # --- called / named NAME ----------------------------------------------------------------
    for i in range(n):
        if T[i] in ("called", "named", "titled") and i + 1 < n:
            j = i + 1
            k = j
            while k < n and k - j < 6 and not p.toks[k].kind and (T[k] not in sc.ALL_MARKERS or (
                    T[k] == "at" and k + 1 < n and (p.toks[k + 1].kind == "num" or T[k + 1] in sc.NUMBER_WORDS))) \
                    and T[k] not in ext.COURTESY_WORDS and T[k] not in sc.FOLDER_WORDS:
                if T[k] in sc.SPAN_STOPS:
                    # "Homework and Projects" is one name unless a real command follows the "and"
                    if not (T[k] == "and" and k + 1 < n and k > j and (k + 1) not in explained
                            and T[k + 1] not in sc.ALL_MARKERS and T[k + 1] not in sc.DEICTIC_WORDS):
                        break
                k += 1
            k = trim_tail(p, j, k)
            while k > j + 1 and T[k - 1] in ("the", "a", "an", "of", "to", "and", "is", "at"):
                k -= 1                       # function words belong INSIDE a name, never at its end
            if k > j and j not in used:
                add("NAME", j, k, " ".join(R[j:k]))
    # --- "<name> folder" / "folder <name>" ------------------------------------------------------
    for i in range(n):
        if T[i] in sc.FOLDER_WORDS and i not in used:
            if i > 0 and eligible(i - 1) and T[i - 1] not in sc.KNOWN_FOLDERS:
                add("FOLDER", i - 1, i + 1, R[i - 1])
                used.discard(i)
                used.add(i)
            elif i + 1 < n and eligible(i + 1) and (i == 0 or T[i - 1] not in sc.NAME_MARKERS):
                add("FOLDER", i, i + 2, R[i + 1])
    # --- extension lists --------------------------------------------------------------------
    i = 0
    while i < n:
        if i not in used and _ext_word(T[i]) and not p.toks[i].kind:
            exts, j = [], i
            while j < n and (_ext_word(T[j]) or (T[j] in {"and", "or", "files", "file", "documents"} and j + 1 < n
                                                  and (_ext_word(T[j + 1]) or T[j] in {"files", "file"}))) \
                    and not p.toks[j].kind:
                if _ext_word(T[j]):
                    exts.append("." + _ext_word(T[j]))
                j += 1
            while j > i and T[j - 1] in {"and", "or"}:
                j -= 1
            if exts:
                ms.append(Mention("EXT", i, j, ",".join(dict.fromkeys(exts)), "", None))
                used.update(range(i, j))
                i = j
                continue
        i += 1
    for cat, exts in sc.EXT_CATEGORIES.items():
        ct = cat.split()
        for i in range(n - len(ct) + 1):
            if T[i:i + len(ct)] == ct and not (set(range(i, i + len(ct))) & used):
                ms.append(Mention("EXT", i, i + len(ct), ",".join(exts), "", None))
                used.update(range(i, i + len(ct)))
    # --- entities ------------------------------------------------------------------------------
    for kind, idxs in (("APP", ent_app), ("SERVICE", ent_srv)):
        for grp in _runs(idxs):
            if not set(grp) & used:
                ms.append(Mention(kind, grp[0], grp[-1] + 1, " ".join(R[grp[0]:grp[-1] + 1]), "", None))
                used.update(grp)
    # --- "the original" = the source of an earlier copy ---------------------------------------------
    for i in range(n):
        if T[i] == "original" and i not in used and i > 0 and T[i - 1] in ("the", "that", "this", "my"):
            ms.append(Mention("DEICTIC", i - 1, i + 1, "original", "original", None, "file"))
            used.update((i - 1, i))
    # --- deictic ---------------------------------------------------------------------------------
    for i in range(n):
        w = T[i]
        if w not in sc.DEICTIC_WORDS or i in used or p.toks[i].kind:
            continue
        nxt = T[i + 1] if i + 1 < n else ""
        hint, hi = None, i + 1
        if nxt in sc.DEICTIC_NOUNS:
            hint, hi = sc.DEICTIC_NOUNS[nxt], i + 2
        if w in ("here", "there", "it", "them"):
            pass
        elif w in ("this", "that", "these", "those", "selected", "current"):
            if not (hint or nxt == "" or nxt in sc.ALL_MARKERS or nxt in sc.SPAN_STOPS or (i + 1) in explained):
                continue                    # "this" before a verb-concept ("this EXISTS") is a pronoun
        if w == "that" and i > 0 and not (hint or nxt == "" or nxt in sc.ALL_MARKERS or (i + 1) in explained):
            continue
        ms.append(Mention("DEICTIC", i, hi, w, w, None, hint or ("folder" if w in ("here", "there") else None)))
        used.update(range(i, hi))
    # --- bare leftovers ------------------------------------------------------------------------
    i = 0
    while i < n:
        if eligible(i):
            j = i
            while j < n and eligible(j):
                j += 1
            j2 = trim_tail(p, i, j)
            if j2 > i:
                ms.append(Mention("BARE", i, j2, " ".join(R[i:j2]), restore(p, i, j2), None))
            used.update(range(i, j))
            i = j
        else:
            i += 1
    ms.sort(key=lambda m: m.lo)
    ordn = 0
    for m in ms:
        m.marker = _marker_before(p, m.lo, explained)
        if m.kind in ("FILE", "PATH", "KNOWN", "FOLDER", "NAME", "BARE", "DEICTIC", "QUOTED"):
            m.ordinal = ordn
            ordn += 1
    return ms


def _ext_word(t: str) -> Optional[str]:
    if t in sc.EXT_WORDS:
        return sc.FORMAT_ALIASES.get(t, t)
    if len(t) > 3 and t.endswith("s") and t[:-1] in sc.EXT_WORDS:
        return sc.FORMAT_ALIASES.get(t[:-1], t[:-1])
    return None


def _runs(idxs: List[int]) -> List[List[int]]:
    out: List[List[int]] = []
    for i in idxs:
        if out and i == out[-1][-1] + 1:
            out[-1].append(i)
        else:
            out.append([i])
    return out


# =============================================================================================
# 3. joint assignment of mentions to roles
# =============================================================================================
def _score(spec, m: Mention) -> float:
    base = sc.COMPAT[spec["type"]].get(m.kind, 0.0)
    if base <= 0:
        return 0.0
    if not spec["required"] and m.kind == "BARE" and m.marker not in spec["cues"]:
        return 0.0         # an OPTIONAL slot is never filled by a stray word: it needs "in/from/called ..."
    s = base
    if m.marker in spec["cues"]:
        s += 1.0
    if m.marker in spec["anti"]:
        s -= 1.6
    if spec.get("loc_anti") and m.kind in ("KNOWN", "FOLDER", "PATH") and m.marker in spec["loc_anti"]:
        s -= 1.5               # "in documents" says WHERE the item is; it is not the item
    if spec["pos"] is not None and m.ordinal == spec["pos"]:
        s += 0.3 if not m.marker else 0.05      # spoken order breaks ties; a marker still outranks it
    if m.kind == "QUOTED" and spec["type"] in ("newname", "destname", "filename", "query"):
        s += 0.3
    return s


def assign(specs: List[dict], ms: List[Mention]) -> Tuple[Dict[str, Tuple[Mention, float]], List[str]]:
    specs = [s for s in specs if s["type"] in sc.COMPAT]
    best: Tuple[float, Dict[str, Tuple[Mention, float]]] = (-1e9, {})
    second = -1e9

    def rec(k: int, used: Set[int], cur: Dict[str, Tuple[Mention, float]], total: float):
        nonlocal best, second
        if k == len(specs):
            if total > best[0] + 1e-9:
                second, best = best[0], (total, dict(cur))
            elif total > second:
                second = total
            return
        spec = specs[k]
        rec(k + 1, used, cur, total)
        for idx, m in enumerate(ms):
            if idx in used:
                continue
            s = _score(spec, m)
            if s < spec["min"]:
                continue
            cur[spec["slot"]] = (m, s)
            rec(k + 1, used | {idx}, cur, total + s + (2.0 if spec["required"] else 0.5))
            del cur[spec["slot"]]

    rec(0, set(), {}, 0.0)
    amb = []
    if best[1] and second > -1e8 and best[0] - second < 0.15:
        amb.append("two assignments are nearly equally good")
    return best[1], amb


# =============================================================================================
# 4. bespoke extractors
# =============================================================================================
def _num_value(p: Parsed, i: int) -> Optional[int]:
    tk = p.toks[i]
    if tk.kind == "num":
        try:
            return int(float(tk.value))
        except ValueError:
            return None
    w = tk.norm
    if w in sc.NUMBER_WORDS:
        v = sc.NUMBER_WORDS[w]
        if v in (20, 30, 40, 50, 60, 70, 80, 90) and i + 1 < len(p.toks) and p.toks[i + 1].norm in sc.NUMBER_WORDS \
                and 1 <= sc.NUMBER_WORDS[p.toks[i + 1].norm] <= 9:
            return v + sc.NUMBER_WORDS[p.toks[i + 1].norm]
        return v
    return None


_LABELS = {"word", "words", "phrase", "string", "term", "text", "message", "following", "sentence", "line"}
_LABEL_DETS = {"the", "a", "an", "this", "that", "these", "those", "following", "exact", "following"}


def skip_label(p: Parsed, j: int, end: int) -> int:
    """Skip "the word" / "the text" / "a phrase" before a dictated value, but never a determiner that is
    part of the value itself ("copy THE code is blue ..." keeps its "the")."""
    T = p.T
    while j < end and T[j] in _LABEL_DETS and j + 1 < end and T[j + 1] in _LABELS:
        j += 2
    while j < end and T[j] in _LABELS and j + 1 < end and T[j + 1] in ("is", "reads", "says", "saying", "that"):
        j += 2
    while j < end and T[j] in ("that", "saying", "says") and j + 1 < end:
        j += 1
    if j < end and T[j] in _LABELS and j + 1 < end and T[j] != "message" and p.toks[j + 1].kind != "num":
        # "copy text hello ..." : a bare label word
        if T[j] in ("text", "word", "phrase", "string"):
            j += 1
    return j


def x_dims(p: Parsed) -> Dict[str, str]:
    T, out = p.T, {}
    for i, t in enumerate(p.toks):
        m = re.fullmatch(r"(\d+)x(\d+)", t.norm)
        if m:
            return {"width": m.group(1), "height": m.group(2)}
    for i in range(len(T) - 2):
        a, b, c = _num_value(p, i), T[i + 1], _num_value(p, i + 2)
        if a is not None and c is not None and b in ("x", "by", "times", "\u00d7") and not p.toks[i].percent:
            return {"width": str(a), "height": str(c)}
    for i in range(len(T)):
        v = _num_value(p, i)
        if v is None or p.toks[i].percent:
            continue
        nxt = T[i + 1] if i + 1 < len(T) else ""
        nxt2 = T[i + 2] if i + 2 < len(T) else ""
        prv = T[i - 1] if i else ""
        if nxt in ("wide", "width") or (nxt in ("pixels", "px", "pixel") and nxt2 in ("wide", "width")) or prv == "width":
            out["width"] = str(v)
        elif nxt in ("tall", "high", "height") or (nxt in ("pixels", "px", "pixel") and nxt2 in ("tall", "high", "height")) \
                or prv in ("height", "tall"):
            out["height"] = str(v)
        elif prv == "width":
            out["width"] = str(v)
    return out


def x_scale(p: Parsed) -> Optional[str]:
    T = p.T
    for i, t in enumerate(p.toks):
        if t.kind == "num" and t.percent:
            return str(int(float(t.value)))
        if re.fullmatch(r"(\d+(?:\.\d+)?)x", t.norm) and not re.fullmatch(r"\d+x\d+", t.norm):
            return str(int(float(t.norm[:-1]) * 100))
    for i, w in enumerate(T):
        if w in sc.SCALE_WORDS:
            if w == "half" and i + 1 < len(T) and T[i + 1] in ("past", "way"):
                continue
            return str(sc.SCALE_WORDS[w])
    return None


def x_count(p: Parsed) -> Optional[str]:
    T = p.T
    for i, w in enumerate(T):
        if w in ("top", "first", "biggest", "heaviest", "busiest", "worst") and i + 1 < len(T):
            for j in (i + 1, i + 2):
                if j < len(T):
                    v = _num_value(p, j)
                    if v is not None:
                        return str(v)
    for i in range(len(T)):
        v = _num_value(p, i)
        if v is not None and not p.toks[i].percent:
            return str(v)
    return None


def x_days(p: Parsed) -> Optional[str]:
    T = p.T
    for i in range(len(T)):
        v = _num_value(p, i)
        if v is None:
            continue
        nxt = T[i + 1] if i + 1 < len(T) else ""
        if nxt.startswith(("day", "-day")):
            return str(v)
        if nxt == "week" or nxt.startswith("-week"):
            return str(v * 7)
    for i, w in enumerate(T):
        if w == "week" and i > 0 and T[i - 1] in ("next", "a", "the", "this", "coming", "whole", "entire", "following"):
            return "7"
        if w == "weekend":
            continue
    return None


def x_audio(p: Parsed) -> Optional[str]:
    s = " " + " ".join(p.T) + " "
    if re.search(r" (audio|mp3|sound|music) (only|version)|(only|just) (the )?(audio|sound|music)|as (audio|mp3|music)|"
                 r"(extract|rip|get) (the )?(audio|sound)| audio ", s) and not re.search(r"\b(no|without|not) audio", s):
        return "true"
    return None


def x_quality(p: Parsed) -> Optional[str]:
    T = p.T
    has_ctx = any(w in T for w in ("quality", "compression", "level", "setting"))
    for i, w in enumerate(T):
        if w in sc.QUALITY_WORDS and (has_ctx or w in ("lowest", "highest", "maximum", "max", "minimum")):
            return sc.QUALITY_WORDS[w]
    return None


def x_suggest(p: Parsed) -> Optional[str]:
    T = p.T
    for i, w in enumerate(T):
        if w.startswith("suggest"):
            neg = any(x in T[max(0, i - 3):i] for x in ("no", "without", "dont", "not", "never"))
            return "false" if neg else "true"
    return None


def x_format(p: Parsed) -> Optional[str]:
    T = p.T
    found = None
    for i, w in enumerate(T):
        two = " ".join(T[i:i + 2])
        cand = two if two in sc.FORMAT_WORDS else w
        if cand in sc.FORMAT_WORDS and not p.toks[i].kind:
            j = i - 1
            while j >= 0 and T[j] in ("a", "an", "the", "pure", "plain"):
                j -= 1
            if j >= 0 and T[j] in ("to", "into", "as", "in", "->", "format", "a") or (i > 0 and T[i - 1] in ("to", "into", "as")):
                f = sc.FORMAT_ALIASES.get(cand, cand)
                found = f
    return found


def x_dayoffset(p: Parsed) -> Optional[str]:
    T = p.T
    for i in range(len(T)):
        v = _num_value(p, i)
        if v is None or i + 1 >= len(T) or not T[i + 1].startswith(("day", "week")):
            continue
        mult = 7 if T[i + 1].startswith("week") else 1
        rest = T[i + 2:i + 4]
        if "ago" in rest:
            return str(-v * mult)
        if "from" in rest or "ahead" in rest or "later" in rest or "hence" in rest or (i > 0 and T[i - 1] == "in"):
            return str(v * mult)
    for w in p.T:
        if w in ("tomorrow", "tomorrows"):
            return "1"
        if w in ("yesterday", "yesterdays"):
            return "-1"
    return None


def x_url(p: Parsed) -> Optional[str]:
    for t in p.toks:
        if t.kind == "url":
            return t.value
    return None


def _span_after(p: Parsed, start: int, stops: Set[str], max_len: int = 12, skip_det: bool = True) -> Optional[Tuple[int, int]]:
    T, n = p.T, len(p.toks)
    j = start
    while skip_det and j < n and T[j] in sc.DETERMINERS and T[j] not in ("this", "that"):
        j += 1
    k = j
    while k < n and k - j < max_len and T[k] not in stops and not (T[k] in sc.SPAN_STOPS):
        k += 1
    return (j, k) if k > j else None


def x_websearch(p: Parsed, trace) -> Optional[Tuple[str, Tuple[int, int]]]:
    T, n = p.T, len(p.toks)
    for t in p.toks:
        if t.kind == "quoted":
            return t.value, (t.i, t.i + 1)
    trig = None
    for i, w in enumerate(T):
        if w in _SEARCH_TRIGGERS:
            trig = i
            break
    if trig is None:
        return None
    j = trig + 1
    while j < n and (T[j] in _WEB_FILLERS or (T[j] in ("the", "a") and j + 1 < n and T[j + 1] in ("web", "internet", "net"))):
        j += 1
    if j >= n:
        return None
    j = skip_label(p, j, n)
    k = trim_tail(p, j, n)
    if k - 1 > j and T[k - 1] == "web" and T[k - 2] in ("the", "on"):
        k -= 2
    elif k - 2 > j and T[k - 2] == "on" and T[k - 1] in {"google", "bing", "youtube"}:
        k -= 2
    elif k - 1 > j and T[k - 1] in {"online", "google", "bing"}:
        k -= 1
    k = trim_tail(p, j, k)
    return (_join(p, j, k), (j, k)) if k > j else None


def x_pattern(p: Parsed) -> Optional[Tuple[str, Tuple[int, int]]]:
    T, n = p.T, len(p.toks)
    for t in p.toks:
        if t.kind == "quoted":
            return t.value, (t.i, t.i + 1)
    cues = {"for", "containing", "contain", "contains", "including", "includes", "has", "having", "with", "mention", "mentions"}
    stops = {"in", "inside", "under", "within", "from", "across", "throughout", "on"}
    best = None
    for i, w in enumerate(T):
        if w in cues:
            j = skip_label(p, i + 1, n)
            k = j
            while k < n and T[k] not in stops and T[k] not in sc.SPAN_STOPS:
                k += 1
            k = trim_tail(p, j, k)
            if k > j and not all(T[q] in _PRONOUNS for q in range(j, k)):
                best = (_join(p, j, k), (j, k))
                if w in ("for", "containing", "contain", "contains", "including", "includes"):
                    break
    return best


def x_qrcontent(p: Parsed) -> Optional[Tuple[str, Tuple[int, int]]]:
    for t in p.toks:
        if t.kind == "url":
            return t.value, (t.i, t.i + 1)
    for t in p.toks:
        if t.kind == "quoted":
            return t.value, (t.i, t.i + 1)
    T, n = p.T, len(p.toks)
    for i, w in enumerate(T):
        if w in ("for", "of", "saying", "says", "containing", "encoding", "with"):
            j = skip_label(p, i + 1, n)
            k = j
            while k < n and T[k] not in ("called", "named", "save", "as", "and") and not p.toks[k].kind == "file":
                k += 1
            k = trim_tail(p, j, k)
            if k > j and not all(T[q] in _PRONOUNS | ext.COURTESY_WORDS for q in range(j, k)):
                return _join(p, j, k), (j, k)
    return None


def x_clipvalue(p: Parsed) -> Optional[Tuple[str, Tuple[int, int]]]:
    T, n = p.T, len(p.toks)
    for t in p.toks:
        if t.kind == "quoted":
            return t.value, (t.i, t.i + 1)
    c = next((i for i, w in enumerate(T) if w == "clipboard"), None)
    if c is None:
        return None
    # "... <value> to/on/onto/in my clipboard"
    k = c
    while k > 0 and T[k - 1] in ("my", "the", "your", "this"):
        k -= 1
    if k > 0 and T[k - 1] in ("to", "on", "onto", "in", "into"):
        end = k - 1
        verbs = {"copy", "put", "set", "place", "store", "stick", "drop", "paste", "save"}
        v = next((i + 1 for i in range(end) if T[i] in verbs), 0)    # the value starts after the placing verb
        v = skip_label(p, v, end)
        if end > v:
            return _join(p, v, end), (v, end)
    # "set my clipboard to <value>"
    for i in range(c + 1, n):
        if T[i] in ("to", "as", "say", "says", "with"):
            j = skip_label(p, i + 1, n)
            if j < n:
                return _join(p, j, n), (j, n)
    return None


def x_typetext(p: Parsed) -> Optional[Tuple[str, Tuple[int, int]]]:
    T, n = p.T, len(p.toks)
    for t in p.toks:
        if t.kind == "quoted":
            return t.value, (t.i, t.i + 1)
    verb = next((i for i, w in enumerate(T) if w in _TYPE_VERBS), None)
    if verb is None:
        return None
    mk = [i for i in range(verb + 1, n) if T[i] in ("into", "in", "on", "inside", "onto")]
    if mk and T[verb + 1:mk[0]]:
        j = skip_label(p, verb + 1, mk[0])
        return (_join(p, j, mk[0]), (j, mk[0])) if mk[0] > j else None
    # "in the search box type hello"
    pre = [i for i in range(0, verb) if T[i] in ("into", "in", "on", "inside")]
    if pre and verb + 1 < n:
        return _join(p, verb + 1, n), (verb + 1, n)
    return None


def x_target(p: Parsed, intent: str, claimed: Set[int]) -> Optional[Tuple[str, Tuple[int, int]]]:
    T, n = p.T, len(p.toks)
    if intent == "TYPE_INTO_ELEMENT":
        verb = next((i for i, w in enumerate(T) if w in _TYPE_VERBS), None)
        if verb is None:
            return None
        mk = [i for i in range(verb + 1, n) if T[i] in ("into", "in", "on", "inside", "onto") and i not in claimed]
        if mk:
            j = mk[-1] + 1
            while j < n and T[j] in (sc.DETERMINERS - {"this"}):
                j += 1
            k = trim_tail(p, j, n)
            return (_join(p, j, k), (j, k)) if k > j else None
        pre = [i for i in range(0, verb) if T[i] in ("into", "in", "on", "inside")]
        if pre:
            j = pre[0] + 1
            while j < verb and T[j] in sc.DETERMINERS:
                j += 1
            return (_join(p, j, verb), (j, verb)) if verb > j else None
        return None
    verb = next((i for i, w in enumerate(T) if w in _CLICK_VERBS), None)
    if verb is None:
        return None
    j = verb + 1
    while j < n and T[j] in ({"on", "at", "the", "a", "my", "that", "this"} | {"double", "right"}):
        j += 1
    k = trim_tail(p, j, n)
    for q in range(j, k):
        if T[q] in sc.SPAN_STOPS:
            k = q
            break
    return (_join(p, j, k), (j, k)) if k > j else None


def x_city(p: Parsed, ms: List[Mention], allow_bare: bool = True) -> Optional[Tuple[str, Tuple[int, int]]]:
    T, n = p.T, len(p.toks)
    for i, w in enumerate(T):
        if w in ("in", "for", "at", "of", "near", "around"):
            j = i + 1
            if j >= n or T[j] in _NO_CITY or T[j] in sc.TIME_WORDS or p.toks[j].kind == "num" or T[j] in sc.NUMBER_WORDS \
                    or T[j] in _PRONOUNS or T[j] in _CITY_NOISE or T[j] in ext.COURTESY_WORDS:
                continue
            if T[j] in sc.DETERMINERS and T[j] not in ("the", "new"):      # "new" starts New York / New Delhi
                continue
            if T[j] == "the":
                j += 1
                if j >= n:
                    continue
            k = j
            while k < n and not (T[k] in sc.TIME_WORDS or T[k] in sc.ALL_MARKERS or T[k] in sc.SPAN_STOPS
                                 or T[k] in ext.COURTESY_WORDS
                                 or T[k] in {"like", "right", "tonight", "is", "will", "be", "going", "looking"}
                                 or p.toks[k].kind or T[k] in sc.NUMBER_WORDS):
                k += 1
            if k > j:
                return _join(p, j, k), (j, k)
    for m in ms if allow_bare else ():           # "paris weather" (weather only; "what date WILL it be" has no city)
        if m.kind == "BARE" and not any(w in T[m.lo:m.hi] for w in sc.TIME_WORDS | _CITY_NOISE | _PRONOUNS):
            return m.raw or m.value, (m.lo, m.hi)
    return None


def x_app(p: Parsed, ms: List[Mention]) -> Optional[Tuple[str, Tuple[int, int]]]:
    for m in ms:
        if m.kind == "APP":
            return m.value, (m.lo, m.hi)
    for m in ms:
        if m.kind == "FILE" and m.value.lower().endswith(".exe"):
            return re.sub(r"\.exe$", "", m.value, flags=re.I), (m.lo, m.hi)
    bare = [m for m in ms if m.kind == "BARE"]
    if bare:
        m = bare[0]
        words = [w for w in (m.raw or m.value).split() if w.lower() not in sc.APP_NOISE]
        if words:
            return " ".join(words), (m.lo, m.hi)
    for m in ms:
        if m.kind == "NAME":
            return m.value, (m.lo, m.hi)
    return None


def x_process(p: Parsed, ms: List[Mention]) -> Optional[Tuple[str, Tuple[int, int]]]:
    for m in ms:
        if m.kind == "APP":
            return m.value, (m.lo, m.hi)
    for m in ms:
        if m.kind == "FILE" and m.value.lower().endswith(".exe"):
            return re.sub(r"\.exe$", "", m.value, flags=re.I), (m.lo, m.hi)
    for m in ms:
        if m.kind == "BARE":
            words = [w for w in (m.raw or m.value).split() if w.lower() not in _PROC_NOISE]
            if words:
                return " ".join(words), (m.lo, m.hi)
    return None


def x_service(p: Parsed, ms: List[Mention]) -> Optional[Tuple[str, Tuple[int, int]]]:
    for m in ms:
        if m.kind == "SERVICE":
            return m.value, (m.lo, m.hi)
    for m in ms:
        if m.kind == "BARE":
            words = [w for w in (m.raw or m.value).split() if w.lower() not in _PROC_NOISE | {"service", "services"}]
            if words:
                return " ".join(words), (m.lo, m.hi)
    return None


# =============================================================================================
# 5. filling a whole intent
# =============================================================================================
def fill(p: Parsed, intent: str, trace) -> SlotResult:
    res = SlotResult(intent)
    specs = sc.SCHEMA.get(intent, [])
    if not specs:
        return res
    ms = find_mentions(p, trace)
    res.mentions = ms
    T = p.T
    claimed: Set[int] = set()

    def put(slot, value, kind="", why="", span=(0, 0), source="text"):
        if value not in (None, ""):
            res.slots[slot] = SlotValue(slot, value, kind, source, why, span=span)
            claimed.update(range(*span))

    # --- bespoke text extractors first: they claim their words so item slots do not reuse them -----
    for spec in specs:
        typ, slot = spec["type"], spec["slot"]
        if not typ.startswith("x:"):
            continue
        h = typ[2:]
        if h == "url":
            v = x_url(p); put(slot, v, "URL", "the link in the message")
        elif h == "audio":
            put(slot, x_audio(p), "BOOL", "asked for audio only")
        elif h == "suggest":
            put(slot, x_suggest(p), "BOOL", "mentioned suggestions")
        elif h == "quality":
            put(slot, x_quality(p), "ENUM", "a quality word")
        elif h == "format":
            put(slot, x_format(p), "FORMAT", "the format after to/into/as")
        elif h == "dims":
            d = x_dims(p)
            if slot in d:
                put(slot, d[slot], "NUM", "from a dimension in the message")
        elif h == "scale":
            put(slot, x_scale(p), "PERCENT", "a percentage or size word")
        elif h == "count":
            put(slot, x_count(p), "NUM", "the number asked for")
        elif h == "days":
            put(slot, x_days(p), "NUM", "the number of days")
        elif h == "dayoffset":
            put(slot, x_dayoffset(p), "NUM", "tomorrow / yesterday as a day offset")
        elif h in ("websearch", "pattern", "qrcontent", "clipvalue", "typetext"):
            r = {"websearch": lambda: x_websearch(p, trace), "pattern": lambda: x_pattern(p),
                 "qrcontent": lambda: x_qrcontent(p), "clipvalue": lambda: x_clipvalue(p),
                 "typetext": lambda: x_typetext(p)}[h]()
            if r:
                put(slot, r[0], "TEXT", f"free text ({h})", r[1])
        elif h == "target":
            r = x_target(p, intent, claimed)
            if r:
                put(slot, r[0], "TEXT", "the UI element named", r[1])
        elif h == "extlist":
            e = [m for m in ms if m.kind == "EXT"]
            if e:
                put(slot, ",".join(dict.fromkeys(",".join(m.value for m in e).split(","))), "EXT",
                    "file types named", (e[0].lo, e[-1].hi))
        elif h == "clipext":
            f = next((m for m in ms if m.kind == "FILE" and "." in m.value), None)
            if f:
                put(slot, f.value.rsplit(".", 1)[1].lower(), "EXT", "the file's extension")
            else:
                fm = x_format(p)
                if fm:
                    put(slot, fm, "EXT", "the format named")
        elif h == "city":
            r = x_city(p, ms, allow_bare=intent not in ("GET_TIME", "GET_DATE"))
            if r:
                put(slot, r[0], "CITY", "place named", r[1])
        elif h in ("app", "process", "service"):
            fn = {"app": x_app, "process": x_process, "service": x_service}[h]
            ent = any(m.kind in ("APP", "SERVICE") or (m.kind == "FILE" and m.value.lower().endswith(".exe")) for m in ms)
            ref = next((m for m in ms if m.kind == "DEICTIC" and m.hint == "app"), None)
            if ref and not ent:                       # "close this app": whichever app is in play, not a name
                res.slots[slot] = SlotValue(slot, None, "DEICTIC", "deictic", f"'{ref.value}' refers to an app already in play",
                                            ref=ref.value, hint="app", span=(ref.lo, ref.hi))
                claimed.update(range(ref.lo, ref.hi))
                continue
            r = fn(p, ms)
            if r:
                put(slot, r[0], h.upper(), f"the {h} named", r[1])
    # --- joint assignment for the remaining (mention-based) slots --------------------------------
    free = [m for m in ms if not (set(range(m.lo, m.hi)) & claimed)]
    loc_markers = sc.LOC_INTENTS.get(intent)
    if loc_markers:
        specs = [dict(sp, loc_anti=loc_markers) if sp["slot"] == "path" else sp for sp in specs]
    asg_specs = specs + ([sc.S("_loc", "folder", False, None, loc_markers, set(), 0.9)] if loc_markers else [])
    chosen, amb = assign(asg_specs, free)
    res.ambiguous += amb
    for spec in specs:
        slot = spec["slot"]
        if slot in chosen:
            m, sc_ = chosen[slot]
            if m.kind == "DEICTIC":
                val = "." if m.value == "here" and spec["type"] == "folder" else None
                res.slots[slot] = SlotValue(slot, val, "DEICTIC", "deictic" if val is None else "inferred",
                                            f"'{m.value}' refers to something already in play", ref=m.value, hint=m.hint,
                                            span=(m.lo, m.hi))
            else:
                val = m.value
                kind = m.kind
                if spec["type"] == "filename" and slot == "filename" and kind == "FILE":
                    pass
                res.slots[slot] = SlotValue(slot, val, kind, "text", f"{kind.lower()} after '{m.marker or 'start'}' (score {sc_:.2f})",
                                            span=(m.lo, m.hi))
    loc = chosen.get("_loc")
    if loc and loc[0].kind == "DEICTIC" and loc[0].value != "here":
        res.slots["_loc"] = SlotValue("_loc", None, "DEICTIC", "deictic", f"'{loc[0].value}' says where", ref=loc[0].value,
                                      hint="folder", span=(loc[0].lo, loc[0].hi))
    if loc and "path" in res.slots and res.slots["path"].value and loc[0].kind != "DEICTIC":
        sv = res.slots["path"]
        if sv.kind in ("FILE", "NAME", "BARE", "FOLDER", "QUOTED"):
            sep = "" if loc[0].value.endswith("\\") else "\\"
            res.slots["path"] = SlotValue("path", loc[0].value + sep + sv.value, sv.kind, "text",
                                          f"{sv.value!r} located in {loc[0].value!r}", span=sv.span)
            res.notes.append(f"'{sv.value}' is in {loc[0].value}")
    for slot, msg in sc.UNSUPPORTED.get(intent, {}).items():
        if slot in res.slots and res.slots[slot].value:
            res.unsupported.append(slot)
            res.question = msg.format(city=res.slots[slot].value)
    _reason(p, intent, res, ms)
    validate(p, intent, res)
    _collect_targets(p, intent, res, ms)
    return res


# =============================================================================================
# 6. reasoning over the filled slots
# =============================================================================================
def _ext_of(name: str) -> str:
    base = re.split(r"[\\/]", name)[-1]
    return "." + base.rsplit(".", 1)[1].lower() if "." in base.strip(".") else ""


def _collect_targets(p: Parsed, intent: str, res: SlotResult, ms: List[Mention]) -> None:
    """"delete notes.txt and report.docx": more than one target joined by and / commas becomes a list, which the
    planner turns into one step per target (never one path glued from two names)."""
    if intent not in ("DELETE_ITEM", "OPEN_ITEM", "COPY_ITEM", "MOVE_ITEM", "ITEM_PROPERTIES", "READ_FILE", "RENAME_ITEM"):
        return
    sv = res.slots.get("path")
    if not sv or not sv.value or sv.kind != "FILE":
        return
    T = p.T
    first = next((m for m in ms if m.kind == "FILE" and m.value == sv.value.split("\\")[-1]), None)
    if first is None:
        return
    extras, lo = [], first.hi
    for m in ms:
        if m.kind == "FILE" and m.lo >= lo and m.value != first.value:
            gap = T[lo:m.lo]
            if all(g in ("and", "or", "also", "plus") for g in gap) and (m.marker in (None, "and")):
                extras.append(m.value)
                lo = m.hi
            else:
                break
    if extras:
        res.multi["path"] = [sv.value] + [(sv.value.rsplit("\\", 1)[0] + "\\" + e) if "\\" in sv.value else e for e in extras]
        res.notes.append(f"{len(res.multi['path'])} targets: {', '.join(res.multi['path'])}")


def rename_inherit(res: SlotResult) -> None:
    """"rename a.txt to b" keeps the extension. Re-run by the planner once "it" has been bound."""
    S = res.slots
    if res.intent != "RENAME_ITEM" or "path" not in S or "new_name" not in S:
        return
    path, new = S["path"].value, S["new_name"]
    if not path or not new.value or new.source == "inferred":
        return
    src_ext = _ext_of(path)
    if src_ext and not _ext_of(new.value) and new.kind in ("BARE", "NAME", "QUOTED") and S["path"].kind in ("FILE", "ITEM"):
        S["new_name"] = SlotValue("new_name", new.value + src_ext, new.kind, "inferred",
                                  f"kept the original '{src_ext}' extension", span=new.span)
        res.notes.append(f"new name had no extension, so '{src_ext}' was kept")


def _reason(p: Parsed, intent: str, res: SlotResult, ms: List[Mention]) -> None:
    S = res.slots
    rename_inherit(res)
    if intent == "RENAME_ITEM" and "path" in S and "new_name" in S and S["path"].value and S["new_name"].value:
        src_ext, new = _ext_of(S["path"].value), S["new_name"].value
        if False:
            S["new_name"] = SlotValue("new_name", new + src_ext, S["new_name"].kind, "inferred",
                                      f"kept the original '{src_ext}' extension", span=S["new_name"].span)
            res.notes.append(f"new name had no extension, so '{src_ext}' was kept")
        if S["path"].value.lower() == S["new_name"].value.lower():
            res.notes.append("the new name is the same as the old one")
            res.missing.append("new_name")
            res.question = f"{S['path'].value} already has that name. What should I rename it to?"
            del S["new_name"]
    # move / copy: destination may not be the item itself
    if intent in ("MOVE_ITEM", "COPY_ITEM") and "path" in S and "dest" in S and S["path"].value and S["dest"].value:
        if S["path"].value.lower() == S["dest"].value.lower() and intent == "MOVE_ITEM":
            res.notes.append("source and destination are the same")
            res.missing.append("dest")
            del S["dest"]
    # sanity: a file-like value cannot be a folder destination for MOVE
    if intent == "MOVE_ITEM" and "dest" in S and S["dest"].kind == "FILE":
        res.notes.append("the destination looks like a file name; a move needs a folder")
    # make file: keep the file name as given
    if intent == "GROUP_FILES_BY_EXTENSION" and "dest_name" in S and S["dest_name"].kind == "KNOWN":
        pass
    # required / at-least-one
    for spec in sc.SCHEMA.get(intent, []):
        if spec["required"] and spec["slot"] not in S and spec["slot"] not in res.missing:
            res.missing.append(spec["slot"])
    group = sc.AT_LEAST_ONE.get(intent)
    if group and not any(g in S for g in group):
        res.missing.append("_resize")
    if res.missing and not res.question:
        slot = res.missing[0]
        tmpl = sc.ASK_INTENT.get((intent, slot)) or sc.ASK.get(slot, f"What {slot.replace('_', ' ')} should I use?")
        known = {k: (v.value or v.ref or "it") for k, v in S.items()}
        try:
            res.question = tmpl.format(**{"path": known.get("path", "it")})
        except Exception:
            res.question = tmpl


# =============================================================================================
# 7. safety validation: a value is checked before anything may act on it
# =============================================================================================
_PATHY_SLOTS = {"path", "dest", "new_name", "root", "filename", "dest_name"}


def _bad_name(slot: str, value: str, kind: str) -> Optional[str]:
    if kind in ("DEICTIC", "KNOWN") or not value:
        return None
    if value.startswith(("\\\\", "//")):
        return "a network (UNC) path is not something I create or change by name"
    parts = [x for x in re.split(r"[\\/]", value) if x]
    for i, part in enumerate(parts):
        if i == 0 and re.fullmatch(r"[A-Za-z]:", part):
            continue
        low = part.lower().rstrip(". ")
        if any(c in sc.INVALID_NAME_CHARS for c in part.replace(":", "") if c != "\\"):
            bad = next(c for c in part if c in sc.INVALID_NAME_CHARS)
            return f"'{part}' contains {bad!r}, which a file name cannot hold (and is a shell hazard)"
        if low.split(".")[0] in sc.RESERVED_NAMES:
            return f"'{part}' is a reserved Windows device name"
        if part == "..":
            return "'..' would leave the current folder"
        if part == "." and slot != "path":
            return "a name cannot be '.'"
        if re.search(r"\$\(|\$\{|%[A-Za-z_]+%", part):
            return f"'{part}' looks like a shell expansion"
    return None


def validate(p: Parsed, intent: str, res: SlotResult) -> None:
    S = res.slots
    T = p.T
    # names / paths
    for slot in list(S):
        sv = S[slot]
        if slot in _PATHY_SLOTS and sv.value:
            why = _bad_name(slot, sv.value, sv.kind)
            if why:
                res.notes.append(why)
                del S[slot]
                res.missing.append(slot)
                res.question = f"I can't use that name: {why}. What should it be?"
    # an "app" is a program name, never a command line
    for slot in ("app_name", "process", "process_name", "service_name"):
        sv = S.get(slot)
        if sv and sv.value:
            v = sv.value
            words = v.split()
            if (any(w.startswith(("-", "/")) for w in words[1:]) or "\\" in v or ":" in v or "|" in v or ";" in v
                    or "&" in v or (words and words[0].lower() in sc.SHELL_HOSTS and len(words) > 1)):
                res.notes.append(f"'{v}' looks like a command line, not a name")
                del S[slot]
                res.missing.append(slot)
                res.question = "I only open or stop programs by name, not command lines. Which program do you mean?"
            elif slot in ("process", "process_name") and v.lower().replace(".exe", "") in sc.PROTECTED_PROCESSES:
                res.risks.append(f"'{v}' is a protected system process; stopping it can crash or log you out")
    # shell characters in a name-bearing command are never silently truncated or dropped
    name_bearing = any(sp["slot"] in _PATHY_SLOTS | {"app_name", "process", "process_name", "service_name"}
                       for sp in sc.SCHEMA.get(intent, []))
    if name_bearing:
        m = re.search(r"[;|&`<>]|\$\(|\$\{", re.sub(r"(\"[^\"]*\"|'[^']*')", "", p.text))
        if m:
            # a name that was cut at a shell character is not the name the user meant: drop it and ask
            for sl in [k for k in S if k in _PATHY_SLOTS | {"app_name", "process", "process_name", "service_name"}]:
                del S[sl]
            first = next(sp["slot"] for sp in sc.SCHEMA.get(intent, []) if sp["slot"] in _PATHY_SLOTS | {"app_name", "process", "process_name", "service_name"})
            if first not in res.missing:
                res.missing.append(first)
            res.notes.append(f"shell character {m.group(0)!r} in a name")
            res.question = f"A name can't contain {m.group(0)!r}. What should I call it?"
        host = re.search(r"\b(" + "|".join(sorted(sc.SHELL_HOSTS)) + r")(\.exe)?\s+[-/\\\w]*[-/\\]", p.text, re.I)
        if host and intent in ("LAUNCH_APP", "KILL_PROCESS", "FIND_PROCESS"):
            res.risks.append(f"'{host.group(0).strip()}...' is a command line, not just a program name")
            res.slots.pop("app_name", None)
            res.missing.append("app_name")
            res.question = "I only open programs by name, not with options or commands. Which program do you mean?"
    # "delete line 2 in notes.txt" edits the CONTENT of a file; deleting the file would be the wrong, irreversible reading
    if intent == "DELETE_ITEM" and re.search(
            r"\b(line|lines|row|rows|word|words|paragraph|paragraphs|sentence|sentences|character|characters|column|columns)\b"
            r"(?!\s+(?:file|files|folder|folders|document|documents|doc|docs))(?:\s+\S+){0,2}?\s+(?:in|of|from|inside)\b",
            p.text, re.I):
        res.unsupported.append("path")
        res.question = ("I can delete a whole file or folder, but I can't remove lines or text inside a file. "
                        "Do you want to delete the file itself instead?")
    # mass actions on destructive commands, and on moves (a mass move is as hard to undo as a mass delete)
    if intent in sc.DESTRUCTIVE_INTENTS or intent == "MOVE_ITEM":
        quant = [w for w in T if w in sc.QUANTIFIERS]
        concrete = any(sv.kind in ("FILE", "PATH", "APP", "PROCESS") and sv.value for sv in S.values())
        if quant and not concrete:
            res.risks.append(f"'{quant[0]}' would affect many items at once, not one thing")
            res.question = (f"'{quant[0]}' would affect many items at once, so I won't do that on a guess. "
                            f"Tell me the exact {'process' if intent == 'KILL_PROCESS' else 'file or folder'}.")
            for slot in ("path", "process"):
                if slot in S and S[slot].kind in ("BARE", "FOLDER", "KNOWN", "DEICTIC"):
                    pass
    if intent in sc.DESTRUCTIVE_INTENTS and "path" in S and S["path"].value:
        low = S["path"].value.lower().replace("/", "\\")
        if low.rstrip("\\") in ("c:", "d:", "e:", "") or any(part in low.split("\\") for part in sc.PROTECTED_PATH_PARTS) \
                or re.fullmatch(r"[a-z]:\\?", low):
            res.risks.append(f"'{S['path'].value}' is a system location or a whole drive")
    # creating or moving INTO a system location is as risky as deleting there: it needs an explicit OK
    if intent in ("MAKE_FILE", "MAKE_FOLDER", "MOVE_ITEM", "COPY_ITEM", "RENAME_ITEM"):
        for slot in ("path", "dest", "new_name"):
            sv = S.get(slot)
            if not sv or not sv.value:
                continue
            low = sv.value.lower().replace("/", "\\")
            if (any(part in low.split("\\") for part in sc.PROTECTED_PATH_PARTS)
                    or re.fullmatch(r"[a-z]:\\?", low)):
                res.risks.append(f"'{sv.value}' is a system location or a whole drive")
                break
    # a rename only changes the name: a path in the new name would silently move the item
    sv = S.get("new_name")
    if intent == "RENAME_ITEM" and sv and sv.value and re.search(r"[\\/]", sv.value):
        res.notes.append("a new name cannot contain a folder separator")
        del S["new_name"]
        res.missing.append("new_name")
        res.question = "A new name can't include a folder path (that would move the item). What should it be called?"
    # reorganising a whole folder moves many files: when no folder is NAMED it hits whatever folder is current
    if intent in ("SORT_FOLDER_BY_TYPE", "ORGANIZE_FILES_BY_TOPIC", "GROUP_FILES_BY_EXTENSION"):
        sv = S.get("path")
        if sv is None or not sv.value or sv.value == ".":
            res.risks.append("this moves many files around in the current folder")
