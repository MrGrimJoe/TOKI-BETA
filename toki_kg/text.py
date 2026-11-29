"""
text.py -- turning a raw message into tokens plus structural features.

Everything here is deterministic string work. The only "understanding" is
what the graph adds on top.

Author: MrMIB
"""
import re
from dataclasses import dataclass, field
from typing import List, Set, Tuple

STOPWORDS = {
    "a", "an", "the", "please", "me", "my", "can", "you", "could", "would",
    "to", "of", "for", "and", "is", "it", "this", "that", "on", "in", "at",
    "do", "i", "want", "need", "what", "why", "who", "when", "where",
    "which", "how", "does", "did", "doing", "was", "were", "be", "been",
    "being", "mean", "means", "meant", "hi", "hello", "hey", "going",
    "there", "are", "am", "so", "very", "with", "some", "any", "im", "ive",
}

# Words that carry no meaning of their own in a command ("make it louder",
# "give me the time"): they never count as unexplained.
LIGHT = {
    "make", "get", "give", "let", "put", "take", "have", "bring", "see",
    "now", "right", "just", "here", "current", "currently", "again",
    "out", "up", "off", "all", "about", "tell", "show", "check", "also",
    "your", "our", "us", "then", "too", "only", "still", "really",
    "every", "each",
}

DEICTIC = {"this", "that", "these", "those", "it", "them", "here", "selected"}
DETERMINERS = {"the", "a", "an", "my", "this", "that", "these", "those", "it", "all", "some", "every", "each"}
MODALS = {"please", "can", "could", "would", "will", "to", "just", "now", "kindly", "pls"}
WH = {"what", "whats", "which", "who", "whos", "how", "when", "where", "wheres", "why", "is", "are", "does", "do", "did", "was", "will", "can", "could", "hows"}
NEGATORS = {"dont", "not", "never", "no", "without", "cant", "wont", "nothing", "isnt", "doesnt"}

_SUFFIXES = (".exe", ".txt", ".docx", ".xlsx", ".pdf", ".jpg", ".png")

_RE_URL = re.compile(r"(https?://\S+|www\.\S+)", re.I)
_RE_PATH = re.compile(r"([a-zA-Z]:[\\/][^\s]*|(?:\.{1,2}[\\/]|~[\\/])[^\s]*|[\\/][\w\-. ]+[\\/][^\s]*)")
_RE_FILE = re.compile(r"\b[\w\-]+\.(?:txt|docx?|xlsx?|pdf|jpe?g|png|gif|csv|json|md|py|zip|rar|7z|tar|gz|mp3|mp4|wav|exe|pptx?|log|ini|cfg|bat|ps1|js|html?|css|xml|ya?ml|sql)\b", re.I)
_RE_QUOTED = re.compile(r"\"[^\"]+\"|'[^']+'")
_RE_NUM = re.compile(r"\b\d+(?:\.\d+)?\b")


def normalize(text: str) -> str:
    text = text.lower().strip()
    for suffix in _SUFFIXES:
        text = text.replace(suffix, " ")
    text = text.replace("'", "").replace("\u2019", "").replace("\u2018", "")
    text = re.sub(r"[^\w\s{}\-]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def variants(tok: str) -> Tuple[str, ...]:
    """The token plus conservative inflection variants, for lexicon lookup."""
    out = [tok]
    n = len(tok)
    if n > 3 and tok.endswith("ies"):
        out.append(tok[:-3] + "y")
    if n > 3 and tok.endswith("es"):
        out.append(tok[:-2])
    if n > 3 and tok.endswith("s") and not tok.endswith("ss"):
        out.append(tok[:-1])
    if n > 5 and tok.endswith("ing"):
        out += [tok[:-3], tok[:-3] + "e"]
        if len(tok) > 6 and tok[-4] == tok[-5]:
            out.append(tok[:-4])
    if n > 4 and tok.endswith("ed"):
        out += [tok[:-2], tok[:-1], tok[:-3] + "y" if tok.endswith("ied") else tok[:-2]]
    return tuple(dict.fromkeys(out))


@dataclass
class Features:
    raw: str
    tokens: List[str]
    slot_tokens: Set[int] = field(default_factory=set)      # indices that are slot-like values
    slot_kinds: dict = field(default_factory=dict)          # index -> kind
    question: bool = False
    imperative: bool = False
    deictic: bool = False
    declarative: bool = False
    howto: bool = False
    deliberative: bool = False       # "should i delete x", "is it safe to kill y": asks ABOUT acting, never an order
    permission: bool = False         # "can i move x": ambiguous (question or polite request), so never silent for writes
    exe_idx: Set[int] = field(default_factory=set)   # file tokens that are programs ("explorer.exe")
    has_percent: bool = False        # "50%" / "50 percent": the % sign is lost when numbers become slots
    definitional: bool = False      # "what is a hostname", "what does uptime mean": asks for an explanation
    negated_at: Set[int] = field(default_factory=set)       # token indices preceded by a negator

    @staticmethod
    def imperative_override(toks) -> bool:
        """"this folder, delete it" style: a comma-less deictic opener followed by a verb is rare; keep False."""
        return False

    def content_idx(self) -> List[int]:
        return [i for i, t in enumerate(self.tokens)
                if t not in STOPWORDS and i not in self.slot_tokens]


def hedge_present(toks) -> bool:
    return bool({"wish", "might", "maybe", "perhaps", "someday", "hope"} & set(toks[:6]))


_RE_DISFL = re.compile(r"(?<![\w'\"])(?:u+m+|u+h+|h+m+|e+r+m+|a+h+)(?![\w'\"])[,.]?\s*", re.I)
_RE_STUTTER = re.compile(r"\b([A-Za-z']+)(?:\s+\1\b)+", re.I)


def clean_disfluency(text: str) -> str:
    """Voice transcripts: drop unambiguous fillers ("um", "uh", "hmm") and stutters ("open open notepad"), but never
    inside quotes, where the user is dictating exact text."""
    parts = re.split(r"(\"[^\"]*\")", text)
    for i in range(0, len(parts), 2):
        parts[i] = _RE_STUTTER.sub(r"\1", _RE_DISFL.sub("", parts[i]))
    return re.sub(r"\s{2,}", " ", "".join(parts)).strip()


def extract(raw: str) -> Features:
    """Replace slot-like values with placeholder tokens, then tokenize."""
    kinds = []
    orig_raw, raw = raw, clean_disfluency(raw)

    file_vals: List[str] = []

    def _sub(pattern, kind, s):
        def repl(m):
            kinds.append(kind)
            if kind == "file":
                file_vals.append(m.group(0))
            return f" slot{kind} "
        return pattern.sub(repl, s)

    s = raw
    s = _sub(_RE_QUOTED, "quoted", s)
    s = _sub(_RE_URL, "url", s)
    s = _sub(_RE_PATH, "path", s)
    s = _sub(_RE_FILE, "file", s)
    s = _sub(_RE_NUM, "num", s)
    norm = normalize(s)
    toks = norm.split()
    feats = Features(raw=orig_raw, tokens=toks)
    nfile = 0
    for i, t in enumerate(toks):
        if t.startswith("slot") and t[4:] in {"quoted", "url", "path", "file", "num"}:
            feats.slot_tokens.add(i)
            feats.slot_kinds[i] = t[4:]
            if t[4:] == "file":
                if nfile < len(file_vals) and file_vals[nfile].lower().endswith(".exe"):
                    feats.exe_idx.add(i)
                nfile += 1
    first = toks[0] if toks else ""
    feats.question = raw.strip().endswith("?") or first in WH
    feats.deictic = any(t in DEICTIC for t in toks)
    feats.imperative = bool(toks) and first not in WH and first not in {"i", "my", "we", "the", "it", "this", "that", "there", "im"}
    feats.declarative = (len(toks) > 2 and toks[1] in {"is", "are", "was", "were", "has", "have"}
                         and not feats.question)
    # a subject-first sentence with no request marker is a statement ("i copied my homework")
    subj = {"i", "we", "he", "she", "they", "my", "his", "her", "their", "our", "the", "this"}
    asks = {"want", "need", "would", "could", "can", "please", "wanna", "gotta", "should", "let", "lets", "pls"}
    if (len(toks) > 2 and toks[0] in subj and not feats.question and not (asks & set(toks[:4]))
            and not feats.imperative_override(toks)):
        feats.declarative = True
    # "the time is WHAT", "today is WHAT day of the week": a wh-word in the middle makes it a question, not a statement
    if feats.declarative and ({"what", "which", "whats"} & set(toks)) and not hedge_present(toks):
        feats.declarative = False
    # talking ABOUT or TO the assistant is not an order ("your new name is joe", "you are slow")
    if toks and (toks[0] in {"your", "youre"} or toks[:2] in (["you", "are"], ["you", "re"], ["you", "were"], ["you", "have"])):
        feats.declarative = True
    # A definition request wants an answer, not an action, even when the topic is a command word.
    # "what is a hostname" is definitional; "what is the time" / "what is my ip address" are not.
    ask_word = toks[0] in {"what", "whats", "whatre"} if toks else False
    after = toks[2:] if toks[:1] == ["what"] else toks[1:]
    feats.definitional = bool(
        (len(toks) > 2 and ask_word and after[:1] in (["a"], ["an"]))
        or (len(toks) > 2 and ask_word and bool({"mean", "means", "meaning"} & set(toks)))
        or (len(toks) > 1 and toks[0] in {"define", "explain"})
        or toks[:2] == ["meaning", "of"])
    # questions ABOUT acting are not orders
    pair = tuple(toks[:2])
    feats.deliberative = bool(
        pair in {("should", "i"), ("should", "we"), ("shall", "i"), ("shall", "we"), ("what", "happens"), ("what", "if"),
                 ("why", "would"), ("why", "should"), ("why", "do"), ("why", "did"), ("would", "it"), ("what", "would"),
                 ("are", "you"), ("were", "you"), ("who", "are"), ("who", "made")}
        or toks[:3] in (["what", "do", "you"], ["what", "are", "you"], ["how", "are", "you"], ["what", "can", "you"],
                        ["what", "did", "you"], ["how", "do", "you"], ["where", "do", "you"])
        or (toks[:1] == ["is"] and len(toks) > 3 and toks[1] in {"it", "that", "this"} and toks[2] in
            {"safe", "ok", "okay", "fine", "possible", "allowed", "wise", "smart", "bad", "good", "worth", "necessary",
             "legal", "dangerous", "risky", "normal", "a"}))
    feats.permission = pair in {("can", "i"), ("could", "i"), ("may", "i"), ("can", "we"), ("could", "we")}
    # "what is the command / shortcut / best way to ..." is a how-to
    if len(toks) > 3 and (toks[:3] in (["what", "is", "the"], ["whats", "the", "command"]) or toks[0] == "whats") \
            and toks[2 if toks[0] == "whats" else 3] in {"command", "shortcut", "way", "syntax", "easiest", "best", "fastest"}:
        feats.howto = True
    # "tell me how to get rid of x", "what can i do to remove y", "any idea how to delete z": asking for advice, not ordering
    _advice_prefix = {"tell", "show", "teach", "explain", "help", "me", "us", "you", "know", "say", "please", "can", "could",
                      "would", "hey", "toki", "any", "idea", "i", "need", "want", "to", "wanna", "pls", "kindly", "just"}
    k = 0
    while k < len(toks) and toks[k] in _advice_prefix:
        k += 1                                  # "tell me HOW TO ...": how-to opens the request. "google HOW TO ..." does not.
    if k < len(toks) - 1 and toks[k] == "how" and toks[k + 1] in {"to", "do", "can", "should", "would", "could"}:
        feats.howto = True
    if toks[:3] in (["what", "can", "i"], ["what", "should", "i"], ["what", "do", "i"], ["what", "could", "i"],
                    ["what", "shall", "i"], ["any", "idea", "how"], ["any", "tips", "on"]):
        feats.deliberative = True
    # hedged / hypothetical first-person statements are not requests ("i wish i could kill x", "maybe i will move y")
    hedge = {"wish", "might", "maybe", "perhaps", "someday", "hope", "eventually", "supposedly", "apparently"}
    if hedge & set(toks[:6]) and not feats.question:
        feats.declarative = True
    feats.has_percent = bool(re.search(r"\d\s*(%|percent\b)", raw, re.I))
    feats.howto = feats.howto or (len(toks) > 2 and toks[0] in {"how", "hows"}
                                  and toks[1] in {"do", "can", "to", "should", "would", "could"})
    # a negator reaches over a few words ("do not WANT YOU TO delete x"), up to the next contrast
    for i, t in enumerate(toks):
        if t in NEGATORS:
            for j in range(i + 1, min(len(toks), i + 12)):
                if toks[j] in {"but", "then", "instead", "however", "just", "only"}:
                    break
                feats.negated_at.add(j)      # stopwords too: "do not WHAT IS IN x" is an action alias made of them
    return feats


def edit_distance(a: str, b: str, cap: int = 2) -> int:
    """Damerau (optimal string alignment) distance, early-exit above `cap`."""
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev2, prev = None, list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if prev2 is not None and i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        if min(cur) > cap:
            return cap + 1
        prev2, prev = prev, cur
    return prev[-1]
