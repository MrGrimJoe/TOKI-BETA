"""
metamorphic.py -- test the reasoner WITHOUT knowing the right answer.

A metamorphic relation says: "if I transform the input in way T, the output must change in way R".
No labelled data needed, so it can be pointed at ANY sentence source (generated cases, the Tier-A
phrasing corpus, a log of real user messages) and finds bugs the labelled sets never will.

Relations
  R1 courtesy      adding "please / can you / ... thanks" never changes intent or slots
  R2 case          UPPER-casing the whole message never changes intent or (lower-cased) slots
  R3 whitespace    extra spaces, trailing '.', leading/trailing blanks never change anything
  R4 equivariance  swapping a value for another value of the same kind changes ONLY that slot
  R5 negation      putting "do not" / "never" in front of a dispatching message must stop it dispatching
  R6 roles         swapping the two operands of move/copy swaps path and dest (roles follow markers)
  R7 chain         "A then B" plans like A followed by B (when B has no pronoun)
  R8 provenance    every slot value is traceable to the message (nothing invented)

Author: MrMIB
"""
import random
import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from toki_kg import Interpreter, build_base_graph
from toki_kg.plan import Planner
from toki_kg.slots import fill, parse
from toki_kg import slot_schema as sc

PREFIX = ["please ", "can you ", "could you please ", "hey toki, ", "i need you to ", "would you "]
SUFFIX = [" please", " for me", " thanks", " thank you", " right now"]
FILES = ["alpha.txt", "beta_2.pdf", "gamma-3.docx", "delta.csv", "epsilon9.md"]
CITIES = ["rome", "oslo", "delhi", "dubai", "lima"]
TEXTS = ["buy more coffee", "dentist at nine", "the code is blue"]


@dataclass
class Violation:
    relation: str
    text: str
    other: str
    detail: str


def predict(it: Interpreter, text: str) -> Tuple[str, Optional[str], Dict[str, str]]:
    r = it.interpret(text)
    if r.status != "dispatch":
        return r.status, None, {}
    sr = fill(parse(text), r.intent, r.trace)
    return "dispatch", r.intent, {k: v for k, v in sr.args().items()}


def _low(d: Dict[str, str]) -> Dict[str, str]:
    return {k: v.lower().replace("/", "\\") for k, v in d.items()}


def r_courtesy(it, text, base, rnd) -> List[Violation]:
    out = []
    if not _verb_initial(it, text):
        return out                      # "can you weather in paris" is not a sentence
    for t in (rnd.choice(PREFIX) + text, text + rnd.choice(SUFFIX), rnd.choice(PREFIX) + text + rnd.choice(SUFFIX)):
        p = predict(it, t)
        if p[0] != base[0] or p[1] != base[1] or _low(p[2]) != _low(base[2]):
            out.append(Violation("courtesy", text, t, f"{base[1:]} -> {p[1:]}"))
    return out


def r_case(it, text, base, rnd) -> List[Violation]:
    t = text.upper()
    p = predict(it, t)
    if p[:2] != base[:2] or _low(p[2]) != _low(base[2]):
        return [Violation("case", text, t, f"{base[1:]} -> {p[1:]}")]
    return []


def r_space(it, text, base, rnd) -> List[Violation]:
    out = []
    for t in ("  " + text.replace(" ", "  ") + " ", text + ".", text + " !"):
        p = predict(it, t)
        if p[:2] != base[:2] or _low(p[2]) != _low(base[2]):
            out.append(Violation("whitespace", text, t, f"{base[1:]} -> {p[1:]}"))
    return out


def _verb_initial(it, text) -> bool:
    tr = it.interpret(text).trace
    return any(0 in idxs and it.concept_kind.get(cid) == "ACTION" and tr.act.get(cid, 0) > 0
               for cid, idxs in tr.spans.items()) or bool(tr.feats and tr.feats.tokens
                                                           and tr.feats.tokens[0] in ("put", "make", "get", "show", "type"))


def r_negation(it, text, base, rnd) -> List[Violation]:
    out = []
    if not _verb_initial(it, text):
        return out                      # "do not weather in tokyo" has nothing to negate: not a meaningful test
    for neg in ("do not ", "never ", "dont ", "please do not "):
        t = neg + text
        if predict(it, t)[0] == "dispatch":
            out.append(Violation("negation", text, t, "a negated request still dispatched"))
            break
    return out


def _swap_values(text: str, args: Dict[str, str]) -> Optional[Tuple[str, Dict[str, str]]]:
    """Replace one literal value in the text by another of the same kind; return the new text and the
    prediction we EXPECT (the old one with that value replaced)."""
    rnd = random.Random(hash(text) & 0xFFFF)
    for slot, val in args.items():
        base = re.split(r"[\\/]", val)[-1]
        if base in FILES or re.fullmatch(r"[\w\-]+\.\w{2,4}", base):
            new = rnd.choice([f for f in FILES if f != base])
            if base in text:
                return text.replace(base, new), {k: v.replace(base, new) for k, v in args.items()}
        if val in CITIES or slot == "city":
            new = rnd.choice([c for c in CITIES if c != val.lower()])
            if re.search(re.escape(val), text, re.I):
                return re.sub(re.escape(val), new, text, flags=re.I), {k: (new if k == slot else v) for k, v in args.items()}
        if slot in ("value", "text", "query", "pattern") and val in text:
            new = rnd.choice(TEXTS)
            return text.replace(val, new), {k: (new if k == slot else v) for k, v in args.items()}
    return None


def r_equivariance(it, text, base, rnd) -> List[Violation]:
    sw = _swap_values(text, base[2])
    if not sw:
        return []
    t, want = sw
    p = predict(it, t)
    if base[1] == "RENAME_ITEM":               # the inherited extension rightly follows the NEW file
        want = {k: v for k, v in want.items() if k != "new_name"}
        p = (p[0], p[1], {k: v for k, v in p[2].items() if k != "new_name"})
    if p[:2] != base[:2] or _low(p[2]) != _low(want):
        return [Violation("equivariance", text, t, f"expected {want}, got {p[2]} ({p[0]},{p[1]})")]
    return []


_ROLE = re.compile(r"^(?P<verb>\w+) (?P<a>\S+) to (?P<b>\S+)$")


def r_roles(it, text, base, rnd) -> List[Violation]:
    if base[1] not in ("MOVE_ITEM", "COPY_ITEM") or "path" not in base[2] or "dest" not in base[2]:
        return []
    m = _ROLE.match(text.strip())
    if not m:
        return []
    if ("." in m["a"]) != ("." in m["b"]):
        return []                               # file <-> folder swap is not a valid command; skip
    swapped = f"{m['verb']} {m['b']} to {m['a']}"
    p = predict(it, swapped)
    if p[1] == base[1] and p[2].get("path", "").lower() != base[2]["dest"].lower() \
            and p[2].get("dest", "").lower() != base[2]["path"].lower():
        return [Violation("roles", text, swapped, f"operands swapped but {base[2]} -> {p[2]}")]
    return []


_CANON = {v.lower() for v in sc.KNOWN_FOLDERS.values()} | set(sc.KNOWN_FOLDERS)
_ALIAS_BACK = {"jpg": {"jpeg"}, "docx": {"word", "word document"}, "txt": {"text"}, "md": {"markdown"},
               "xlsx": {"excel"}, "pptx": {"powerpoint"}, "yaml": {"yml"}}


def r_provenance(it, text, base, rnd) -> List[Violation]:
    """Nothing invented: each part of each slot value must be in the message, or be a documented normalisation."""
    out = []
    low = re.sub(r"[^a-z0-9]+", " ", text.lower())
    for slot, val in base[2].items():
        if val in ("true", "false"):
            continue
        for part in re.split(r"[\\,]", val):
            part = part.strip()
            if not part or part == ".":
                continue
            toks = re.sub(r"[^a-z0-9]+", " ", part.lower()).strip()
            if toks in low:
                continue
            if part.lower() in _CANON or part.lstrip(".").lower() in sc.EXT_WORDS:
                continue                          # canonical folder names / extension lists
            if any(a in low for a in _ALIAS_BACK.get(part.lower(), ())):
                continue
            if slot in ("width", "height", "scale", "count", "days") and part.isdigit():
                continue                          # number words / "half" / "week" normalise to digits
            if re.fullmatch(r"[a-z]:", part.lower()):
                continue
            # an inherited extension ("rename a.txt to b" -> b.txt) is a documented inference
            if slot == "new_name" and "." in part and re.sub(r"[^a-z0-9]+", " ", part.rsplit(".", 1)[0].lower()).strip() in low:
                continue
            out.append(Violation("provenance", text, "", f"{slot}={val!r}: {part!r} is not in the message"))
    return out


RELATIONS: List[Tuple[str, Callable]] = [("courtesy", r_courtesy), ("case", r_case), ("whitespace", r_space),
                                         ("negation", r_negation), ("equivariance", r_equivariance),
                                         ("roles", r_roles), ("provenance", r_provenance)]


def run(texts: List[str], seed: int = 1, it: Optional[Interpreter] = None, only_dispatching: bool = True):
    it = it or Interpreter(build_base_graph())
    rnd = random.Random(seed)
    viol: List[Violation] = []
    checks = {n: 0 for n, _ in RELATIONS}
    for t in texts:
        base = predict(it, t)
        if only_dispatching and base[0] != "dispatch":
            continue
        for name, fn in RELATIONS:
            checks[name] += 1
            viol += fn(it, t, base, rnd)
    return viol, checks


def r_chain(it, pairs: List[Tuple[str, str]]) -> List[Violation]:
    """A then B plans as plan(A) + plan(B), for pronoun-free B."""
    out = []
    for a, b in pairs:
        joined = Planner(it).plan(f"{a} then {b}")
        pa, pb = Planner(it).plan(a), Planner(it).plan(b)
        got = [(s.intent, s.args) for s in joined.steps]
        want = [(s.intent, s.args) for s in pa.steps + pb.steps]
        if got != want:
            out.append(Violation("chain", f"{a} then {b}", "", f"{got} != {want}"))
    return out


if __name__ == "__main__":
    import sys
    from collections import Counter
    from toki_kg.eval.gen import gen_cases
    texts = [c.text for c in gen_cases(int(sys.argv[1]) if len(sys.argv) > 1 else 21, 5, wrap=False)]
    v, checks = run(texts)
    print("checks:", checks)
    print("violations:", dict(Counter(x.relation for x in v)))
    for x in v[:int(sys.argv[2]) if len(sys.argv) > 2 else 20]:
        print(f"  [{x.relation}] {x.text!r}\n      -> {x.other!r}: {x.detail}")
