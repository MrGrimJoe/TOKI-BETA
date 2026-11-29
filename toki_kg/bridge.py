"""
bridge.py -- plug toki_kg into the app where GraphRouter plugs in.

Same contract as GraphRouter / LayeredGraphRouter (classify, classify_or_ask, close), so orchestrator.py needs
no other change. Three modes, picked with the TOKI_ROUTER environment variable (default "kg"):

  legacy  the old router only; toki_kg is not loaded.
  shadow  the old router decides, toki_kg runs alongside and every prompt where the two differ (and every prompt,
          if TOKI_SHADOW_ALL=1) is appended to toki_shadow_log.jsonl. Nothing the user sees changes. Use this on
          real prompts, then run `python -m toki_kg.shadow_report`.
  kg      toki_kg decides; the old router is only consulted if toki_kg misses.

Anything that goes wrong inside toki_kg fails open to the old router; the bridge never raises.

Author: MrMIB
"""
import json
import os
import threading
import time
from typing import Any, Dict, Iterable, Optional

import re

from .engine import Interpreter
from . import slot_schema as sc
from .slots import fill, parse
from .text import extract as _text_features
from .graph import KnowledgeGraph
from .build import build_base_graph
from .user import UserModel

MODES = ("legacy", "shadow", "kg")
DEFAULT_MODE = "kg"          # what the app uses unless TOKI_ROUTER / TOKI_WCL say otherwise


# ---------------------------------------------------------------------------------------------------------
# "a question is not an order" gate for the commands that cannot be taken back
# ---------------------------------------------------------------------------------------------------------
# These four run immediately (no confirmation step), so a message that merely ASKS about them -- "how do I kill a
# process", "is the recycle bin empty" -- must never reach the dispatcher, from toki_kg or from the legacy router
# that answers when toki_kg misses.
RISKY_INTENTS = frozenset({"DELETE_ITEM", "KILL_PROCESS", "EMPTY_RECYCLE_BIN", "LOCK_WORKSTATION"})
_INFO_LEAD = frozenset({"is", "are", "does", "do", "did", "was", "were", "has", "have", "what", "whats", "which", "who",
                        "whos", "how", "hows", "when", "where", "wheres", "why"})
_LEARN_RE = re.compile(r"\b(learn|understand|know|figure out|find out|explain|teach|wonder|curious)\b.*\bhow\b", re.I)


def not_an_order(text: str) -> Optional[str]:
    """Why `text` talks ABOUT a risky action instead of ordering it (None when it reads as an order)."""
    try:
        f = _text_features(text)
    except Exception:
        return None
    first = f.tokens[0] if f.tokens else ""
    if f.howto or _LEARN_RE.search(text):
        return "how-to"
    if f.deliberative or f.definitional:
        return "question"
    if first in _INFO_LEAD or text.strip().endswith("?"):
        return "question"
    if f.declarative:
        return "statement"
    return None


def _not_an_order_question(reason: str) -> str:
    return ("That sounds like a " + reason + ", not an order, so I haven't done anything. "
            "If you do want me to act, say it plainly (for example: delete report.txt).")


class KgRouter:
    """toki_kg behind the GraphRouter contract."""

    def __init__(self, user_db: str = ":memory:", known_intents: Optional[Iterable[str]] = None,
                 graph: Optional[KnowledgeGraph] = None) -> None:
        self.user = UserModel(user_db)
        self.it = Interpreter(graph or build_base_graph(), user=self.user)
        self.known = set(known_intents) if known_intents else None
        try:
            from .wcl import WclResolver
            self.wcl = WclResolver()
            if self.wcl.conn is None:
                self.wcl = None
        except Exception:
            self.wcl = None

    def _ok(self, intent: Optional[str]) -> bool:
        return bool(intent) and (self.known is None or intent in self.known)

    # Intents that act on a file/folder the message must NAME, and the selection-based ones that need a deictic cue.
    # When such an intent is chosen for a message that names nothing concrete but is, word for word, a Windows
    # Command Library phrase ("Remove file share", "Resize partition"), the library owns it: the app intent
    # would only ask "which file?" about something that was never a file. Everything else keeps the app's
    # long-standing order: its own intents first, the library only when they miss.
    _ITEM = ({n for n, sl in sc.SCHEMA.items() if any(s["required"] and s["type"] in ("item", "newname", "destination", "name", "folder") for s in sl)}
             | {"GENERATE_FILE", "MAKE_FILE", "SORT_FOLDER_BY_TYPE", "ORGANIZE_FILES_BY_TOPIC", "GROUP_FILES_BY_EXTENSION"})
    _CUE = re.compile(r"\b(this|that|it|these|selected|current|highlighted|image|photo|picture|pdf|archive|zip|folder)\b", re.I)

    def _library_owns(self, text: str, r) -> bool:
        if self.wcl is None:
            return False
        if r.intent in self._ITEM:
            sr = fill(parse(text), r.intent, r.trace)
            if any(m.kind in ("FILE", "PATH", "QUOTED", "URL") for m in sr.mentions):
                return False
        elif r.intent and r.intent.endswith("_SELECTED_FILE"):
            if self._CUE.search(text):
                return False
        else:
            return False
        x = self.wcl.resolve(text)
        return x["status"] in ("RESOLVED", "AMBIGUOUS") and x.get("tier") == 1

    def _dispatches(self, r, text: str) -> bool:
        if r.status == "dispatch" and r.intent in RISKY_INTENTS and not_an_order(text):
            return False
        return r.status == "dispatch" and self._ok(r.intent) and not self._library_owns(text, r)

    def classify(self, user_prompt: str) -> Optional[Dict[str, Any]]:
        text, _ = self.it.expand_slang(user_prompt)
        r = self.it.interpret(text)
        return {"intent": r.intent} if self._dispatches(r, text) else None

    def classify_or_ask(self, user_prompt: str) -> Dict[str, Any]:
        text, _ = self.it.expand_slang(user_prompt)
        r = self.it.interpret(text)
        if self._dispatches(r, text):
            return {"intent": r.intent}
        if r.status == "dispatch" and r.intent in RISKY_INTENTS and not_an_order(text):
            return {"ask": _not_an_order_question(not_an_order(text)), "unknown_words": r.unknown_words, "blocked": True}
        if r.status == "ask":
            return {"ask": r.question, "unknown_words": r.unknown_words}
        return {"ask": "I didn't catch that -- can you rephrase?", "unknown_words": r.unknown_words}

    def close(self) -> None:
        pass


class ShadowRouter:
    """The old router decides; toki_kg's answer is logged beside it."""
    toki_mode = "shadow"

    def __init__(self, legacy, kg: KgRouter, log_path: str = "toki_shadow_log.jsonl",
                 log_all: bool = False) -> None:
        self.legacy, self.kg, self.log_path, self.log_all = legacy, kg, log_path, log_all
        self._lock = threading.Lock()

    def _log(self, kind: str, prompt: str, old: Any, new: Any) -> None:
        try:
            o = (old or {}).get("intent") if isinstance(old, dict) else None
            n = (new or {}).get("intent") if isinstance(new, dict) else None
            if o == n and not self.log_all:
                return
            rec = {"ts": round(time.time(), 1), "kind": kind, "text": prompt[:300], "old": o, "new": n,
                   "old_asked": isinstance(old, dict) and "ask" in old,
                   "new_asked": isinstance(new, dict) and "ask" in new}
            with self._lock, open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def classify(self, user_prompt: str):
        old = self.legacy.classify(user_prompt)
        try:
            self._log("classify", user_prompt, old, self.kg.classify(user_prompt))
        except Exception:
            pass
        return old

    def classify_or_ask(self, user_prompt: str):
        old = self.legacy.classify_or_ask(user_prompt)
        try:
            self._log("ask", user_prompt, old, self.kg.classify_or_ask(user_prompt))
        except Exception:
            pass
        return old

    def close(self) -> None:
        self.legacy.close()

    def __getattr__(self, name):          # .db and anything else the app reads off its router
        return getattr(self.legacy, name)


class KgFirstRouter:
    """toki_kg decides; the old router is the fallback on a miss (or if toki_kg errors)."""
    toki_mode = "kg"

    def __init__(self, legacy, kg: KgRouter) -> None:
        self.legacy, self.kg = legacy, kg

    def classify(self, user_prompt: str):
        try:
            r = self.kg.classify(user_prompt)
            if r is not None:
                return r
        except Exception:
            pass
        r = self.legacy.classify(user_prompt)
        if r and r.get("intent") in RISKY_INTENTS and not_an_order(user_prompt):
            return None
        return r

    def classify_or_ask(self, user_prompt: str):
        try:
            r = self.kg.classify_or_ask(user_prompt)
            if "intent" in r:
                return r
            if r.get("blocked"):
                return r
        except Exception:
            pass
        r = self.legacy.classify_or_ask(user_prompt)
        if r.get("intent") in RISKY_INTENTS and not_an_order(user_prompt):
            return {"ask": _not_an_order_question(not_an_order(user_prompt)), "unknown_words": [], "blocked": True}
        return r

    def close(self) -> None:
        self.legacy.close()

    def __getattr__(self, name):
        return getattr(self.legacy, name)


class NullRouter:
    """Stands in for a legacy router that failed to load (e.g. kuzu missing), so kg mode still works."""

    def classify(self, user_prompt: str):
        return None

    def classify_or_ask(self, user_prompt: str):
        return {"ask": "I didn't catch that -- can you rephrase?", "unknown_words": []}

    def close(self) -> None:
        pass


def make_router(legacy, known_intents: Optional[Iterable[str]] = None, mode: Optional[str] = None,
                user_db: str = "toki_user.db", log_path: str = "toki_shadow_log.jsonl"):
    """Wrap `legacy` according to TOKI_ROUTER. Never raises: on any failure the legacy router is returned."""
    mode = (mode or os.environ.get("TOKI_ROUTER", DEFAULT_MODE)).lower()
    if mode not in MODES or mode == "legacy":
        return legacy
    if legacy is None:
        if mode != "kg":
            return legacy
        legacy = NullRouter()
    try:
        kg = KgRouter(user_db=user_db, known_intents=known_intents)
    except Exception:
        return legacy
    if mode == "kg":
        return KgFirstRouter(legacy, kg)
    return ShadowRouter(legacy, kg, log_path, log_all=os.environ.get("TOKI_SHADOW_ALL") == "1")


# ---- the Windows Command Library ---------------------------------------------------------------------------
def _wcl_label(r: Any) -> Optional[str]:
    if not isinstance(r, dict):
        return None
    return r.get("command") if r.get("status") == "RESOLVED" else r.get("status")


class WclShadow:
    toki_mode = "shadow"
    """The Kuzu WCLResolver decides; the pure-Python resolver's answer is logged when it differs."""

    def __init__(self, legacy, kg, log_path: str = "toki_shadow_log.jsonl", log_all: bool = False) -> None:
        self.legacy, self.kg, self.log_path, self.log_all = legacy, kg, log_path, log_all
        self.conn = getattr(legacy, "conn", True)
        self._lock = threading.Lock()

    def resolve(self, query: str):
        old = self.legacy.resolve(query)
        try:
            new = self.kg.resolve(query)
            o, n = _wcl_label(old), _wcl_label(new)
            if o != n or self.log_all:
                rec = {"ts": round(time.time(), 1), "kind": "wcl", "text": query[:300], "old": o, "new": n,
                       "old_asked": False, "new_asked": False}
                with self._lock, open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:
            pass
        return old

    def __getattr__(self, name):                      # close, loose_search, verify_model_suggestion, ...
        return getattr(self.legacy, name)


class WclKgFirst:
    toki_mode = "kg"
    """The pure-Python resolver decides; the Kuzu resolver (if any) answers only when it comes back UNRESOLVED."""

    def __init__(self, legacy, kg) -> None:
        self.legacy, self.kg = legacy, kg
        self.conn = kg.conn

    @staticmethod
    def _gated(query: str, r):
        """A question or how-to about a library command that is not plainly safe must not become a
        "which command did you mean?" prompt (or a confirmation preview) for that command."""
        if not isinstance(r, dict) or r.get("status") not in ("RESOLVED", "AMBIGUOUS"):
            return r
        levels = [r.get("danger_level")]
        for c in (r.get("candidates") or []):
            if isinstance(c, dict):
                levels.append(c.get("danger_level"))
            elif isinstance(c, (tuple, list)) and len(c) > 2:      # (name, syntax, danger_level)
                levels.append(c[2])
        if any(lv and lv != "safe" for lv in levels) and not_an_order(query):
            return {"status": "UNRESOLVED", "tier": None, "loose_candidates": []}
        return r

    def resolve(self, query: str):
        try:
            r = self.kg.resolve(query)
            if r.get("status") != "UNRESOLVED" or self.legacy is None:
                return self._gated(query, r)
        except Exception:
            if self.legacy is None:
                return {"status": "UNRESOLVED", "tier": None, "loose_candidates": []}
        return self._gated(query, self.legacy.resolve(query))

    def close(self) -> None:
        self.kg.close()
        if self.legacy is not None:
            self.legacy.close()

    def __getattr__(self, name):
        return getattr(self.kg, name)


def make_wcl_resolver(legacy, mode: Optional[str] = None, log_path: str = "toki_shadow_log.jsonl"):
    """Wrap (or replace) the Kuzu WCLResolver. Kuzu was archived and its database may not exist: when `legacy` is
    None the pure-Python resolver is used on its own, because there is nothing to shadow. Never raises."""
    mode = (mode or os.environ.get("TOKI_WCL") or os.environ.get("TOKI_ROUTER", DEFAULT_MODE)).lower()
    if mode == "legacy":
        return legacy
    try:
        from .wcl import WclResolver
        kg = WclResolver()
        if kg.conn is None:
            return legacy
    except Exception:
        return legacy
    if legacy is None:
        return kg
    if mode == "kg":
        return WclKgFirst(legacy, kg)
    return WclShadow(legacy, kg, log_path, log_all=os.environ.get("TOKI_SHADOW_ALL") == "1")
