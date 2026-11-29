"""
general_matcher.py -- EXPERIMENTAL fallback for click targets, meant to work in
any app rather than ones it has seen. Not used by TOKI itself: only
tools/clicktest.py runs it, to measure whether it beats the current matcher.

It uses knowledge that holds across apps (words that mean the same thing, what
"box" or "tab" says about a control) and answers only when exactly one element
fits. A wrong click is worse than "I couldn't find it", so ties return None.
"""
import re
from typing import Any, Dict, List, Optional

import app_control as ac

_CONCEPTS = [
    ("close", "dismiss", "exit", "quit", "x"),
    ("search", "find", "lookup"),
    ("setting", "option", "preference", "configure", "gear"),
    ("back", "previous", "backward"),
    ("forward", "next"),
    ("delete", "remove", "trash", "bin", "erase"),
    ("new", "create", "add"),
    ("refresh", "reload"),
    ("minimize", "minimise"),
    ("maximize", "maximise", "enlarge"),
    ("help", "support"),
    ("more", "overflow", "hamburger"),
    ("stop", "cancel", "abort"),
]
_CANON = {word: group[0] for group in _CONCEPTS for word in group}

_TYPE_WORDS = {
    "box": {"Edit", "ComboBox"}, "field": {"Edit", "ComboBox"}, "bar": {"Edit", "ComboBox"},
    "tab": {"TabItem"}, "link": {"Hyperlink"}, "checkbox": {"CheckBox"},
    "button": {"Button"}, "menu": {"MenuItem"}, "dropdown": {"ComboBox"},
}

_FILLER = {"the", "a", "an", "this", "that", "thing", "stuff", "one", "please", "click",
           "press", "tap", "hit", "go", "on", "to", "of", "my", "me", "for", "icon"}


def words(text: str) -> List[str]:
    """Lower-case words; splits camelCase, drops plural 's', maps synonyms."""
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text or "").replace("&", "")
    out = []
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.append(_CANON.get(w, w))
    return out


def _usable(e: Dict[str, Any]) -> bool:
    l, t, r, b = e["rect"]
    return (e.get("control_type") in ac._CLICKABLE_TYPES and e.get("visible", True)
            and e.get("enabled", True) and r > l and b > t)


def find(phrase: str, elements: List[Dict[str, Any]]) -> Optional[int]:
    """Index of the one element that fits the phrase, or None."""
    said = words(phrase)
    hinted = set().union(*(_TYPE_WORDS.get(w, set()) for w in said))
    query = {w for w in said if w not in _FILLER and w not in _TYPE_WORDS}
    if not query:
        return None
    scored = []
    for i, e in enumerate(elements):
        if not _usable(e):
            continue
        name = {w for w in words(e.get("name", "")) if w not in _FILLER}
        ident = set(words(e.get("automation_id", "")))
        if not query <= (name | ident):  # every meaningful word must be explained
            continue
        score = len(query & name) / len(name) if name else 0.0
        if e["control_type"] in hinted:
            score += 1.0
        scored.append((score, i))
    if not scored:
        return None
    best = max(s for s, _ in scored)
    winners = [i for s, i in scored if s == best]
    return winners[0] if len(winners) == 1 else None
