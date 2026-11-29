"""
plan.py -- from one message to an ordered, fully-bound plan.

A message can hold several requests ("make a folder called taxes in documents, then move
receipt.pdf into it and open it"). The planner

  1. splits it on literal conjunctions the user typed (never invents steps), capped at 4;
  2. interprets each piece with the knowledge graph and fills its arguments (slots.py);
  3. keeps DISCOURSE STATE: every step says what it leaves behind (a created folder, the moved
     file at its new location, the renamed item ...), and later steps resolve "it", "there",
     "that folder" against it, type-constrained: "move it into there" binds the item to the
     *file* and "there" to the *folder*, never both to the same thing;
  4. stops at the first step that needs a question (a missing required argument, an ambiguous
     command, an unresolvable "it"), because later steps depend on it;
  5. when two commands tie, lets the ARGUMENTS break the tie: the command whose required
     arguments are all present wins ("joint inference").

Planning never mutates the caller's Discourse; commit() applies a finished plan.

Author: MrMIB
"""
import re
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .engine import Interpretation, Interpreter, Trace
from . import ontology_extension as ext
from .slots import SlotResult, SlotValue, fill, parse, rename_inherit
from . import slot_schema as sc

MAX_STEPS = 4
_SPLIT = re.compile(r"\s*(?:;|,?\s+and\s+then\s+|,?\s+then\s+|,?\s+after\s+that\s*,?\s+|,?\s+afterwards\s*,?\s+|,\s+and\s+)\s*",
                    re.I)
_AND = re.compile(r"\s+and\s+", re.I)


# =============================================================================================
# discourse
# =============================================================================================
@dataclass
class Entity:
    kind: str                       # file | folder | item | app | process
    value: str
    step: int
    via: str = ""


@dataclass
class Discourse:
    entities: List[Entity] = field(default_factory=list)
    step: int = 0

    def touch(self, kind: str, value: str, via: str = "") -> None:
        self.entities = [e for e in self.entities if not (e.kind == kind and e.value.lower() == value.lower())]
        self.entities.append(Entity(kind, value, self.step, via))
        self.entities = self.entities[-24:]

    def resolve(self, ref: str, hint: Optional[str], want: str, exclude: Tuple[str, ...] = ()) -> Optional[Entity]:
        kinds = {"item": {"file", "folder", "item"}, "folder": {"folder"}, "file": {"file", "item"}}.get(want, {"file", "folder", "item"})
        if hint == "app":
            kinds = {"app", "process"}
        elif hint == "file":
            kinds = kinds & {"file", "item"} or {"file", "item"}
        elif hint == "folder":
            kinds = {"folder"}
        if ref == "original":
            return next((e for e in reversed(self.entities) if e.kind == "original"), None)
        for e in reversed(self.entities):
            if e.kind in kinds and e.value.lower() not in exclude:
                return e
        return None

    def copy(self) -> "Discourse":
        return deepcopy(self)


def basename(p: str) -> str:
    return re.split(r"[\\/]", p.rstrip("\\/"))[-1]


def dirname(p: str) -> str:
    parts = re.split(r"[\\/]", p.rstrip("\\/"))
    return "\\".join(parts[:-1])


def join(a: str, b: str) -> str:
    return b if not a else (a if a.endswith(("\\", "/")) else a + "\\") + b


# =============================================================================================
# plan objects
# =============================================================================================
@dataclass
class Step:
    index: int
    text: str
    interp: Interpretation
    slots: Optional[SlotResult] = None
    status: str = "ready"           # ready | ask | confirm | miss | needs_context
    question: Optional[str] = None
    bindings: List[str] = field(default_factory=list)
    joint: Optional[str] = None     # set when arguments broke a tie between commands
    notice: Optional[str] = None    # something the user must be told even when the step is ready
    slang: List[Tuple[str, str]] = field(default_factory=list)   # taught words applied: (word, meaning)

    @property
    def intent(self) -> Optional[str]:
        return self.slots.intent if self.slots else self.interp.intent

    @property
    def args(self) -> Dict[str, str]:
        return self.slots.args() if self.slots else {}


@dataclass
class Plan:
    text: str
    steps: List[Step] = field(default_factory=list)
    status: str = "ready"           # ready | ask | confirm | miss | teach
    question: Optional[str] = None
    final: Optional[Discourse] = None

    @property
    def notices(self) -> List[str]:
        return [s.notice for s in self.steps if s.notice]

    def summary(self) -> str:
        out = []
        for s in self.steps:
            tag = {"ready": "", "ask": "  ?", "confirm": "  (needs OK)", "miss": "  (no match)", "needs_context": "  (needs selection)", "teach": "  (learned)"}[s.status]
            tag += f"  [{s.notice}]" if s.notice else ""
            out.append(f"{s.index + 1}. {s.intent}{s.args if s.args else ''}{tag}"
                       + ("".join(f"\n     bound {b}" for b in s.bindings)))
            if s.question:
                out.append(f"     question: {s.question}")
        return "\n".join(out)


# =============================================================================================
# the planner
# =============================================================================================
_GEN_NOUNS = [(r"\b(poem|poems|poetry|haiku|sonnet|limerick)\b", "poem.txt"),
              (r"\b(story|stories|tale|fable)\b", "story.txt"),
              (r"\b(essay)\b", "essay.txt"), (r"\b(letter)\b", "letter.txt"),
              (r"\b(song|lyrics)\b", "song.txt"), (r"\b(article|blog post)\b", "article.txt"),
              (r"\b(python)\b", "script.py"), (r"\b(javascript|js)\b", "script.js"),
              (r"\b(html|web ?page)\b", "page.html")]


_CALLED = re.compile(
    r"\b(?:called|named|titled)\s+[\"']?([A-Za-z0-9_][A-Za-z0-9_\- ]{0,38}?)[\"']?"
    r"(?=$|[.,;!?]|\s+(?:and|then|in|on|to|with|about|for|that|which|please)\b)", re.I)


def empty_file_for_request(seg: str) -> Tuple[str, str]:
    """GENERATE_FILE needs a model that writes content, which TOKI does not have yet. Instead of silently
    doing nothing (or guessing), the file the person asked for is created empty and the notice says why.
    Returns (file name, notice). A full file name in the request wins ("... called ode.txt"); a bare name keeps
    the kind's extension ("write a poem called ocean" -> ocean.txt); with no name it is named after the thing
    asked for (poem.txt, story.txt, script.py ...)."""
    plain = re.sub(r"https?://\S+", "", seg)
    kind = next((n for pat, n in _GEN_NOUNS if re.search(pat, plain, re.I)), "generated.txt")
    named = re.search(r"(?<![\w/\\])([\w\-]+\.[A-Za-z0-9]{1,5})\b(?!/)", plain)
    if named:
        name = named.group(1)
    else:
        c = _CALLED.search(plain)
        stem = re.sub(r"\s+", " ", c.group(1)).strip(" -_") if c else ""
        name = f"{stem}.{kind.rsplit('.', 1)[1]}" if stem and stem.lower() not in ("it", "this", "that") else kind
    return name, f"I can't generate content just yet, so I created an empty {name} for you to fill in"


class Planner:
    def __init__(self, interpreter: Interpreter, discourse: Optional[Discourse] = None, joint: bool = True) -> None:
        self.it = interpreter
        self.discourse = discourse or Discourse()
        self.joint = joint

    # ---- splitting -------------------------------------------------------------------------------
    def split(self, text: str) -> List[str]:
        masked, stash = text, []
        for m in re.finditer(r"\"[^\"]*\"|(?<!\w)'[^']+'(?!\w)", text):
            stash.append(m.group(0))
        for i, q in enumerate(stash):
            masked = masked.replace(q, f"\x00{i}\x00", 1)
        parts = [x for x in _SPLIT.split(masked.strip()) if x and x.strip()]
        # a bare "and" starts a new request only if BOTH halves are requests on their own
        out: List[str] = []
        for part in parts:
            pieces = _AND.split(part)
            if len(pieces) > 1:
                cur = pieces[0]
                for nxt in pieces[1:]:
                    if self._is_request(cur) and self._starts_with_verb(nxt) and (
                            self._is_request(nxt) or self._PRONOUN.search(nxt)):
                        out.append(cur)
                        cur = nxt
                    else:
                        cur = cur + " and " + nxt
                out.append(cur)
            else:
                out.append(part)
        res = []
        for p in out:
            for i, q in enumerate(stash):
                p = p.replace(f"\x00{i}\x00", q)
            res.append(p.strip(" ,"))
        return res[:MAX_STEPS]

    def _is_request(self, t: str) -> bool:
        return self.it.interpret(t).status in ("dispatch", "ask")

    def _starts_with_verb(self, t: str) -> bool:
        return self._first_is_action(t)

    def _first_is_action(self, t: str) -> bool:
        tr = self.it.interpret(t).trace
        return any(0 in idxs and self.it.concept_kind.get(cid) == "ACTION" and tr.act.get(cid, 0) > 0
                   for cid, idxs in tr.spans.items())

    # ---- one step ----------------------------------------------------------------------------------
    _PRONOUN = re.compile(r"\b(it|them)\b", re.I)

    def _read_through_discourse(self, text: str, d: Discourse) -> str:
        """"open it" says nothing on its own. If the plain reading fails and a pronoun has an obvious
        referent, read it as "open this file/folder" so the graph sees a typed object."""
        if re.search(r"\bthe original\b", text, re.I) and any(e.kind == "original" for e in d.entities):
            return re.sub(r"\bthe original\b", "this original file", text, count=1, flags=re.I)
        if not self._PRONOUN.search(text) or not d.entities:
            return text
        last = d.entities[-1]
        noun = {"folder": "folder", "app": "app", "process": "app"}.get(last.kind, "file")
        return self._PRONOUN.sub(f"this {noun}", text, count=1)

    def _interpret(self, text: str, d: Optional[Discourse] = None) -> Tuple[Interpretation, Optional[str]]:
        r = self.it.interpret(text)
        # discourse breaks the tie: "open chrome and SEARCH cats" -- a browser was just opened, so search means the web
        if (r.status == "ask" and d is not None and any(n == "SEARCH_WEB" for n, _ in r.candidates[:2])
                and any(e.kind == "app" and e.value.lower() in sc.BROWSER_APPS for e in d.entities[-3:])
                and "too close" in r.trace.reason + " " or (r.status == "ask" and d is not None and any(n == "SEARCH_WEB" for n, _ in r.candidates[:2])
                                                             and any(e.kind == "app" and e.value.lower() in sc.BROWSER_APPS for e in d.entities[-3:]))):
            r2 = Interpretation("dispatch", "SEARCH_WEB", r.candidates, None, r.trace, r.unknown_words, r.refs)
            r2.trace.decision = "dispatch"
            r2.trace.reason = "SEARCH_WEB chosen: a browser was just opened, so 'search' means the web"
            return r2, "a browser was just opened"
        if r.status != "dispatch" and d is not None and d.entities:
            alt = self._read_through_discourse(text, d)
            if alt != text:
                r2 = self.it.interpret(alt)
                if r2.status == "dispatch":
                    r2.trace.reason += f" (read '{text}' as '{alt}')"
                    return r2, None
        if not self.joint or r.status != "ask" or len(r.candidates) < 2 or "too close" not in r.trace.reason:
            return r, None
        p = parse(text)
        scored = []
        for name, _ in r.candidates[:2]:
            sr = fill(p, name, r.trace)
            leftover = sum(1 for m in sr.mentions if m.kind in ("FILE", "PATH", "URL", "QUOTED", "KNOWN", "NAME", "FOLDER")
                           and not any(v.span[0] <= m.lo < v.span[1] for v in sr.slots.values()))
            scored.append((name, sr, len(sr.missing), leftover))
        scored.sort(key=lambda x: (x[2], x[3]))
        (a, sa, ma, la), (b, sb, mb, lb) = scored[0], scored[1]
        if ma == 0 and (mb > 0 or lb > la):
            r2 = Interpretation("dispatch", a, r.candidates, None, r.trace, r.unknown_words, r.refs)
            why = (f"{b} is missing {sb.missing} that {a} does not need" if mb > 0
                   else f"{a} explains every value in the message and {b} leaves {lb} unused")
            r2.trace.decision, r2.trace.reason = "dispatch", f"{a} chosen over {b}: {why}"
            return r2, why
        return r, None

    def _segment_for(self, interp: Interpretation, seg: str, d: Discourse) -> str:
        """The text actually interpreted (after reading a pronoun through discourse)."""
        if "(read '" in interp.trace.reason:
            return self._read_through_discourse(seg, d)
        return seg

    def plan(self, text: str) -> Plan:
        d = self.discourse.copy()
        pl = Plan(text)
        taught = self.it.parse_teaching(text)
        if taught is not None:
            nick, meaning, err = taught
            r = Interpretation("miss", None, [], None, Trace(text=text))
            st = Step(0, text, r, status="teach")
            pl.steps.append(st)
            if err:
                st.status, pl.status = "miss", "miss"
                st.question = pl.question = err
            else:
                self.it.teach(nick, meaning)
                pl.status = "teach"
                st.question = pl.question = f"Got it: from now on '{nick}' means '{meaning}'."
            pl.final = d
            return pl
        for idx, seg in enumerate(self.split(text)):
            d.step = idx + 1
            seg, slang = self.it.expand_slang(seg)
            interp, joint = self._interpret(seg, d)
            seg = interp.trace.feats and self._segment_for(interp, seg, d) or seg
            if interp.status == "ask" and re.search(r"\b(items?|things?|entries|stuff|objects?)\b", seg, re.I) \
                    and {n for n, _ in interp.candidates[:2]} == {"COUNT_FILES", "COUNT_FOLDERS"}:
                # "how many items": files and folders both; both are read-only, so answer both
                for name in ("COUNT_FILES", "COUNT_FOLDERS"):
                    r2 = Interpretation("dispatch", name, interp.candidates, None, interp.trace, interp.unknown_words, interp.refs)
                    sr2 = fill(parse(seg), name, interp.trace)
                    st2 = Step(idx, seg, r2, slots=sr2, slang=slang)
                    st2.notice = "'items' means files and folders, so I count both"
                    pl.steps.append(st2)
                continue
            st = Step(idx, seg, interp, joint=joint, slang=slang)
            pl.steps.append(st)
            if interp.status == "ask":
                st.status, st.question = "ask", interp.question
                pl.status, pl.question = "ask", interp.question
                break
            if interp.status != "dispatch":
                st.status = "miss"
                pl.status = "miss"
                break
            sr = fill(parse(seg), interp.intent, interp.trace)
            if interp.intent == "GENERATE_FILE" and not ext.generation_available():
                sr, st.notice = self._no_generation(seg)
            intent = sr.intent
            st.slots = sr
            self._bind(st, sr, d)
            if sr.missing or sr.unsupported:
                st.status, st.question = "ask", sr.question
                pl.status, pl.question = "ask", sr.question
                break
            if sr.risks:
                st.status = "confirm"
                st.question = "This needs your OK first: " + "; ".join(sr.risks) + ". Do you want me to go ahead?"
                pl.status, pl.question = "confirm", st.question
                break
            if st.slang and (self.it.effects.get(intent) == "destructive" or intent in sc.DESTRUCTIVE_INTENTS):
                w, m = st.slang[0]
                st.status = "confirm"
                st.question = (f"You taught me that '{w}' means '{m}', and that is a destructive command here. "
                               "Do you want me to go ahead?")
                pl.status, pl.question = "confirm", st.question
                break
            dropped = self._dropped(sr)
            if dropped:
                st.status = "ask"
                st.question = (f"I found {dropped} in your message but I'm not sure what to do with it, and acting "
                               "without it could do the wrong thing. Can you say it as separate steps?")
                pl.status, pl.question = "ask", st.question
                break
            destructive = self.it.effects.get(intent) == "destructive"
            # "the selected file" may be supplied by the app for a READ; never for something destructive
            external_ok = lambda v: ((v.ref in ("selected", "current") or intent.endswith("_SELECTED_FILE"))   # noqa: E731
                                     and not destructive)
            if any(v.value is None and not external_ok(v) for v in sr.slots.values()):
                v = next(v for v in sr.slots.values() if v.value is None and not external_ok(v))
                st.status = "ask"
                noun = {"folder": "folder", "app": "program"}.get(v.hint, "file or folder")
                st.question = f"Which {noun} do you mean by '{v.ref}'?"
                pl.status, pl.question = "ask", st.question
                break
            if sr.multi.get("path") and len(sr.multi["path"]) > 1:
                targets = sr.multi["path"][:MAX_STEPS]
                st.slots.slots["path"] = SlotValue("path", targets[0], "FILE", "text", "first of several targets",
                                                   span=sr.slots["path"].span)
                self._produce(intent, st.slots, d)
                for k, tgt in enumerate(targets[1:], 1):
                    sr2 = SlotResult(sr.intent, {kk: vv for kk, vv in sr.slots.items()}, notes=list(sr.notes))
                    sr2.slots["path"] = SlotValue("path", tgt, "FILE", "text", f"target {k + 1} of {len(targets)}",
                                                  span=sr.slots["path"].span)
                    st2 = Step(idx, seg, interp, slots=sr2)
                    pl.steps.append(st2)
                    self._produce(intent, sr2, d)
                continue
            self._produce(intent, sr, d)
        pl.final = d
        return pl

    # ---- generation is not available yet -----------------------------------------------------------
    def _no_generation(self, seg: str) -> Tuple[SlotResult, str]:
        name, notice = empty_file_for_request(seg)
        return SlotResult("MAKE_FILE", {"path": SlotValue("path", name, "FILE", "text", "named from the request")}), notice

    def _dropped(self, sr: SlotResult) -> Optional[str]:
        """A quoted name / file / path / link the message mentions that no argument used: acting anyway would
        silently ignore part of the request ("make a folder called "My Stuff" and another called Other")."""
        used = [v.span for v in sr.slots.values() if v.span and v.span[1] > v.span[0]]
        multi = {basename(x).lower() for xs in sr.multi.values() for x in xs}
        slot_vals = {str(v.value).lower() for v in sr.slots.values() if v.value}
        lost = []
        for m in sr.mentions:
            if m.kind not in ("QUOTED", "FILE", "PATH", "URL"):
                continue
            if any(a <= m.lo < b or a < m.hi <= b for a, b in used):
                continue
            val = str(m.value).lower()
            if val in multi or val in slot_vals or basename(val) in multi or any(val in sv for sv in slot_vals):
                continue
            lost.append(str(m.value))
        return (", ".join(f"'{x}'" for x in lost[:3])) if lost else None

    # ---- coreference -----------------------------------------------------------------------------
    def _bind(self, st: Step, sr: SlotResult, d: Discourse) -> None:
        taken: List[str] = [v.value.lower() for v in sr.slots.values() if v.value]
        pend = [v for v in sr.slots.values() if v.value is None and v.kind == "DEICTIC"]
        pend.sort(key=lambda v: v.span[0])
        spec_type = {s["slot"]: s["type"] for s in sc.SCHEMA.get(sr.intent, [])}
        for v in pend:
            if v.ref in ("selected", "current"):
                continue
            want = {"folder": "folder", "item": "item", "newname": "item", "filename": "file"}.get(spec_type.get(v.slot, "item"), "item")
            if v.hint == "app":
                want = "item"
            ent = d.resolve(v.ref, v.hint, want, exclude=tuple(taken))
            if ent is None:
                continue
            sr.slots[v.slot] = SlotValue(v.slot, ent.value, ent.kind.upper(), f"discourse:{ent.step}",
                                         f"'{v.ref}' = {ent.value} (from step {ent.step}: {ent.via})", span=v.span)
            st.bindings.append(f"{v.slot} <- {ent.value!r} (step {ent.step}, {ent.via})")
            taken.append(ent.value.lower())
        rename_inherit(sr)         # "rename it to ideas": the extension is known only once "it" is
        # a located item whose location was a pronoun: "make a file in it" -> Documents\\taxes\\notes.txt
        loc, path = sr.slots.get("_loc"), sr.slots.get("path")
        if loc is not None and loc.value is not None and path is not None and path.value:
            path.value = join(loc.value, path.value)
            path.why += f" (inside {loc.value})"
            del sr.slots["_loc"]

    # ---- what a step leaves behind ----------------------------------------------------------------
    def _produce(self, intent: str, sr: SlotResult, d: Discourse) -> None:
        a = sr.args()
        if intent in ("MOVE_ITEM", "COPY_ITEM") and "path" in a and "dest" in a:
            dest = a["dest"]
            kind = "file" if "." in basename(a["path"]) else "item"
            d.touch("folder", dest, intent)
            if intent == "COPY_ITEM":
                d.touch("original", a["path"], "source of the copy")
            d.touch(kind, join(dest, basename(a["path"])), intent)
        elif intent == "RENAME_ITEM" and "path" in a and "new_name" in a:
            d.touch("file" if "." in a["new_name"] else "item", join(dirname(a["path"]), a["new_name"]), intent)
        elif intent == "GROUP_FILES_BY_EXTENSION" and "dest_name" in a:
            d.touch("folder", join(a.get("path", ""), a["dest_name"]) if a.get("path") else a["dest_name"], intent)
        elif intent in sc.PRODUCES:
            kind, slot = sc.PRODUCES[intent]
            if slot in a:
                if kind == "item":
                    kind = "file" if "." in basename(a[slot]) else "item"
                d.touch(kind, a[slot], intent)
        elif intent in sc.TOUCHES:
            kind, slot = sc.TOUCHES[intent]
            if slot in a:
                v = a[slot]
                if kind in ("folder", "item") and "." in basename(v) and kind == "item":
                    kind = "file"
                d.touch(kind, v, intent)

    # ---- apply a finished plan -----------------------------------------------------------------------
    def commit(self, plan: Plan) -> None:
        if plan.final is not None:
            self.discourse = plan.final
