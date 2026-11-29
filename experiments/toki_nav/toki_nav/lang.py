"""Deterministic instruction parser: text -> Instruction(intent, target, state, payload).

No model, no network. A small concept lexicon maps paraphrases ("bothering me",
"pings") onto canonical tokens; everything it does not know is left to the
correction memory (memory.py) rather than guessed.
"""
from __future__ import annotations
import re
from dataclasses import dataclass, field

# canonical concept -> surface words (already lower-cased, light-stemmed)
CONCEPTS = {
    "notification": "notification notify alert bother annoy interrupt disturb ping popup banner nag",
    "sound": "sound audio volume speaker noise loud mute",
    "display": "display screen monitor brightness resolution",
    "network": "network wifi wi-fi internet connection wireless online",
    "power": "power battery energy sleep",
    "personalization": "personalization theme wallpaper background appearance",
    "account": "account profile login signin",
    "update": "update upgrade patch",
    "save": "save store keep",
    "search": "search lookup",
    "close": "close exit quit dismiss shut",
}
WORD2CONCEPT = {w: c for c, ws in CONCEPTS.items() for w in ws.split()}
STOP = set("""the a an to of for me my please can could you i we want would like that this it
is are be in into on at from with some any so just kindly now where how do does did
and or but there here them they their our your up""".split())
GENERIC = set("setting control option preference page panel app application thing stuff section window".split())
STATE_ON = {"on", "enable", "activate", "check", "tick", "unmute", "allow", "start"}
STATE_OFF = {"off", "disable", "deactivate", "uncheck", "untick", "mute", "stop", "block", "silence"}
BOTHER = r"(bother\w*|annoy\w*|interrupt\w*|disturb\w*|pester\w*|ping\w*|nag\w*|spam\w*)"


def stem(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 5 and w.endswith("ing"):
        w = w[:-3]
        return w[:-1] if len(w) > 2 and w[-1] == w[-2] else w
    if len(w) > 4 and w.endswith("ed"):
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


_WORD = re.compile(r"[a-z0-9][a-z0-9'\-]*")
_CAMEL = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")


def canon_tokens(text: str, keep_stop=False) -> list[str]:
    out = []
    for w in _WORD.findall(text.lower()):
        w = stem(w)
        if not keep_stop and w in STOP:
            continue
        out.append(WORD2CONCEPT.get(w, w))
    return out


def id_tokens(auto_id: str) -> list[str]:
    parts = []
    for chunk in re.split(r"[_\.\-:\s/]+", auto_id or ""):
        parts += [m.lower() for m in _CAMEL.findall(chunk)]
    return [WORD2CONCEPT.get(stem(p), stem(p)) for p in parts if p and stem(p) not in STOP]


@dataclass
class Instruction:
    raw: str
    intent: str                      # navigate|click|type|select|set_state|search|close|stop|activate
    target: list[str] = field(default_factory=list)   # canonical tokens
    target_text: str = ""            # surface words (used to type into search)
    state: str | None = None         # "on" | "off" | None
    payload: str | None = None       # text to type
    scope: list[str] = field(default_factory=list)    # "in the title bar" -> tokens
    app_hint: str | None = None

    @property
    def phrase_key(self) -> str:
        """Order-free key used by correction memory. Generic words are dropped."""
        t = sorted({x for x in self.target if x not in GENERIC})
        return " ".join(t)


def _strip_polite(s: str) -> str:
    s = re.sub(r"^(hey |hi |ok |okay )?(toki[, ]+)?", "", s.strip(), flags=re.I)
    s = re.sub(r"^(please|pls|kindly)\s+", "", s, flags=re.I)
    s = re.sub(r"^(can|could|would) you( please)?\s+", "", s, flags=re.I)
    s = re.sub(r"^(i (want|need|would like|'d like) (you )?to\s+)", "", s, flags=re.I)
    s = re.sub(r"[?!.]+$", "", s).strip()
    return s


def _split_scope(rest: str):
    m = re.search(r"\s(?:in|on|inside|within|at)\s+(?:the\s+)?(.+)$", rest, flags=re.I)
    if m:
        return rest[: m.start()].strip(), canon_tokens(m.group(1))
    return rest.strip(), []


def parse(text: str) -> Instruction:
    s = _strip_polite(text)
    low = s.lower()

    # --- typing / search ---------------------------------------------------
    m = re.match(r"^(?:type|enter|write|input|put)\s+(?P<p>[\"“'].+?[\"”']|.+?)\s+(?:in|into|to|on)\s+(?:the\s+)?(?P<t>.+)$", s, re.I)
    if m:
        p = m.group("p").strip("\"“”'")
        return Instruction(text, "type", canon_tokens(m.group("t")), m.group("t"), payload=p)
    m = re.match(r"^(?:type|enter|write|input)\s+(?P<p>.+)$", s, re.I)
    if m:
        return Instruction(text, "type", [], "", payload=m.group("p").strip("\"“”'"))
    m = re.match(r"^(?:search|look up|google)\s+(?:for\s+)?(?P<p>.+?)(?:\s+(?:in|on)\s+(?:the\s+)?(?P<t>.+))?$", s, re.I)
    if m:
        return Instruction(text, "search", canon_tokens(m.group("t") or "search"), "search",
                           payload=m.group("p").strip("\"“”'"))

    # --- close ---------------------------------------------------------------
    m = re.match(r"^(?:close|exit|quit|dismiss|shut(?: down)?)\b(?P<r>.*)$", s, re.I)
    if m:
        rest, scope = _split_scope(m.group("r"))
        return Instruction(text, "close", canon_tokens(rest), rest, scope=scope)

    if re.match(r"^(done|stop|never ?mind|that'?s all|cancel (the )?task)$", low):
        return Instruction(text, "stop")

    # --- "I don't want X bothering me" -> turn notifications off ---------------
    m = re.match(rf"^i (?:do not|don'?t|dont) (?:want|like) (?P<x>.+?)\s+{BOTHER}.*$", s, re.I)
    if m:
        toks = canon_tokens(m.group("x")) + ["notification"]
        return Instruction(text, "set_state", toks, m.group("x") + " notifications", state="off")
    m = re.match(rf"^(?:make|get|keep) (?P<x>.+?) (?:to )?(?:stop|quit)\s+{BOTHER}.*$", s, re.I)
    if m:
        return Instruction(text, "set_state", canon_tokens(m.group("x")) + ["notification"], m.group("x"), state="off")

    # --- navigation phrased as discovery: "find where I can disable X" ----------
    m = re.match(r"^(?:find|show|tell|help)(?: me)?\s+(?:out\s+)?(?:where|how|the place)\b(?P<r>.*)$", s, re.I)
    if m:
        r = m.group("r")
        state = _state_from(r)
        r = re.sub(r"\b(i|you|we)\s+(can|could|do|would|should)\b", " ", r, flags=re.I)
        toks = [t for t in canon_tokens(r) if t not in STATE_ON | STATE_OFF]
        return Instruction(text, "navigate", toks, r.strip(), state=state)

    # --- set state -----------------------------------------------------------
    m = re.match(r"^(?:turn|switch|toggle|set)\s+(?P<r>.*)$", s, re.I)
    if m:
        r = m.group("r")
        st = _state_from(r) or ("toggle" if low.startswith("toggle") else None)
        r2 = re.sub(r"\b(on|off)\b", " ", r, flags=re.I)
        r2, scope = _split_scope(r2)
        return Instruction(text, "set_state", canon_tokens(r2), r2.strip(), state=st, scope=scope)
    m = re.match(r"^(?P<v>enable|disable|activate|deactivate|mute|unmute|uncheck|untick|check|tick|allow|block|silence)\s+(?P<r>.+)$", s, re.I)
    if m:
        rest, scope = _split_scope(m.group("r"))
        return Instruction(text, "set_state", canon_tokens(rest), rest, state=_state_from(m.group("v")), scope=scope)

    # --- select / click / navigate -------------------------------------------
    m = re.match(r"^(?:select|choose|pick)\s+(?P<r>.+)$", s, re.I)
    if m:
        rest, scope = _split_scope(m.group("r"))
        return Instruction(text, "select", canon_tokens(rest), rest, scope=scope)
    m = re.match(r"^(?:click(?: on)?|press|tap|hit|push)\s+(?P<r>.+)$", s, re.I)
    if m:
        rest, scope = _split_scope(m.group("r"))
        return Instruction(text, "click", canon_tokens(rest), rest, scope=scope)
    m = re.match(r"^(?:open|go to|goto|take me to|bring up|launch|navigate to|head to|show(?: me)?|switch to|get to)\s+(?P<r>.+)$", s, re.I)
    if m:
        rest, scope = _split_scope(m.group("r"))
        return Instruction(text, "navigate", canon_tokens(rest), rest, scope=scope)

    rest, scope = _split_scope(s)
    return Instruction(text, "activate", canon_tokens(rest), rest, scope=scope)


def _state_from(s: str) -> str | None:
    for w in re.findall(r"[a-z]+", s.lower()):
        if w in STATE_OFF:
            return "off"
        if w in STATE_ON:
            return "on"
    return None


_CORR = re.compile(r"^\s*(?:no|nope|wrong|not that|that'?s wrong|incorrect)\b[\s,.!:;-]*(?:i (?:meant|mean|want(?:ed)?)|(?:it'?s|its|the)\b)?\s*(?P<r>.*)$", re.I)


def parse_correction(text: str) -> str | None:
    """'No, I meant notification settings' -> 'notification settings'; None if not a correction."""
    m = _CORR.match(text)
    if not m:
        return None
    return m.group("r").strip(" .!") or None
