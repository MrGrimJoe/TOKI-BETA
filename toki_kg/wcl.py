"""
wcl.py -- the 1,160-command Windows Command Library, resolved in pure Python (no Kuzu, no database file).

Reads wcl_kg/windows_command_library.widened.json and answers `resolve(text)` with the SAME result shape as
wcl_resolver.WCLResolver (status RESOLVED / AMBIGUOUS / UNRESOLVED, command, syntax, danger_level,
requires_admin, requires_confirmation, category, stripped_value, candidates, loose_candidates), so it can sit
where WCLResolver sits in orchestrator.py. It adds one thing the Kuzu resolver never had: the value of a
single-variable command ("flush the dns cache", "stop the print spooler service") is cut out of the message and
checked for shell metacharacters before anything is returned.

Tiers (strict; no scores; the first tier that answers wins):
  1  exact alias or cmdlet name (articles ignored)      one command -> RESOLVED, several -> AMBIGUOUS
  2  alias + trailing value  ("stop service spooler")   command with exactly one variable -> RESOLVED + stripped_value
  3  verb ... noun bracket   ("stop the X service")     same
  4  fuzzy alias (difflib >= 0.9, same length band)     one command -> RESOLVED, several -> AMBIGUOUS
  -  nothing: UNRESOLVED with loose_candidates (never dispatched)

Author: MrMIB
"""
import difflib
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "wcl_kg" / "windows_command_library.widened.json"

FILLER_PREFIXES = ["please ", "could you ", "can you ", "would you ", "i want to ", "i need to ", "how do i ",
                   "how do you ", "how to ", "hey toki ", "toki "]
ARTICLES = {"the", "a", "an", "my", "this", "that"}
VALUE_LEAD = {"called", "named", "to", "for", "on", "in", "of", "with", "at", "from", "by"}
SHELL_CHARS = re.compile(r"[&|;<>`$()\n\r]")


def _load_verb_clusters() -> List[set]:
    """The project's curated verb-synonym clusters (wcl_kg/vocab.py, stdlib only). Fails open to none."""
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("_wcl_vocab", Path(__file__).resolve().parent.parent / "wcl_kg" / "vocab.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return [set(c) for c in mod.VERB_CLUSTERS]
    except Exception:
        return []


def normalize(q: str) -> str:
    q = re.sub(r"[-_]", " ", q.lower().strip())
    q = re.sub(r"[^\w\s]", "", q)
    q = re.sub(r"\s+", " ", q)
    changed = True
    while changed:
        changed = False
        for p in FILLER_PREFIXES:
            if q.startswith(p):
                q, changed = q[len(p):], True
    return q.strip()


# Variables that take CODE, not a name: filling them from natural language would build a command line out of
# somebody's sentence. Commands with one of these are only ever matched word for word (tier 1), never given a value.
CODE_VARS = {"command", "script_block", "scriptblock", "script", "condition", "expression", "filter", "arguments",
             "args", "options", "query"}
PATH_VARS = {"path", "file_path", "directory_path", "source", "destination", "new_path", "old_path"}
FRAGMENT = re.compile(r"^\s*\||\{\{")          # a pipeline stage ("| Where-Object {{ ... }}") cannot run on its own


def _vars(syntax: str) -> List[str]:
    return re.findall(r"\{(\w+)\}", syntax)


def _bare(q: str) -> str:
    return " ".join(w for w in q.split() if w not in ARTICLES)


class WclResolver:
    """Pure-Python drop-in for WCLResolver. `conn` is truthy when the library loaded, None when it did not."""

    def __init__(self, path: Path = DEFAULT_PATH) -> None:
        self.conn: Optional[object] = None
        self.clusters = _load_verb_clusters()
        self.commands: List[dict] = []
        self.by_name: Dict[str, int] = {}
        self.exact: Dict[str, List[int]] = {}
        self.alias_list: List[Tuple[str, int]] = []
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception:
            return
        self.commands = data
        for i, c in enumerate(data):
            self.by_name[c["name"].lower()] = i
            names = {normalize(c["name"])} | {normalize(a) for a in c.get("aliases", [])}
            for a in names:
                if not a:
                    continue
                for key in {a, _bare(a)}:
                    lst = self.exact.setdefault(key, [])
                    if i not in lst:
                        lst.append(i)
                self.alias_list.append((a, i))
        self._by_len: Dict[int, List[Tuple[str, int]]] = {}
        for a, i in self.alias_list:
            self._by_len.setdefault(len(a), []).append((a, i))
        # longest alias first: tier 2/3 want the most specific alias that fits
        self._prefixes = sorted({a for a, _ in self.alias_list}, key=len, reverse=True)
        self.conn = object()

    def close(self) -> None:
        self.conn = None

    def all_aliases(self) -> List[str]:
        return [a for a, _ in self.alias_list]

    # -------------------------------------------------------------------------------------------------
    def _row(self, i: int) -> Tuple[str, str, str]:
        c = self.commands[i]
        return c["name"], c["syntax"], c["danger_level"]

    def _resolved(self, tier: int, i: int, value: Optional[str] = None) -> Dict[str, Any]:
        c = self.commands[i]
        r = {"status": "RESOLVED", "tier": tier, "command": c["name"], "syntax": c["syntax"],
             "danger_level": c["danger_level"], "requires_admin": c.get("requires_admin", False),
             "requires_confirmation": c.get("requires_confirmation", False), "category": c.get("category", "")}
        if value is not None:
            r["stripped_value"] = value
        return r

    def _many(self, tier: int, idx: List[int]) -> Dict[str, Any]:
        return {"status": "AMBIGUOUS", "tier": tier, "candidates": [self._row(i) for i in sorted(set(idx))]}

    @staticmethod
    def _one_var(c: dict) -> bool:
        """May a value from the user's sentence be put into this command? Exactly one variable, a variable that
        takes a name/path (not code), and a command that can run on its own (not a pipeline fragment)."""
        v = _vars(c["syntax"])
        return len(v) == 1 and v[0] not in CODE_VARS and not FRAGMENT.search(c["syntax"])

    @staticmethod
    def _clean_value(v: str) -> Optional[str]:
        words = v.split()
        while words and words[0] in VALUE_LEAD | ARTICLES:
            words.pop(0)
        v = " ".join(words).strip(" \"'")
        return v or None

    def _decide(self, tier: int, idx: List[int], value: Optional[str]) -> Optional[Dict[str, Any]]:
        idx = sorted(set(idx))
        if not idx:
            return None
        if len(idx) > 1:
            return self._many(tier, idx)
        return self._resolved(tier, idx[0], value)

    # -------------------------------------------------------------------------------------------------
    def resolve(self, query: str) -> Dict[str, Any]:
        if self.conn is None:
            return {"status": "UNRESOLVED", "tier": None, "loose_candidates": []}
        res = self._resolve(query)
        if res["status"] == "RESOLVED" and SHELL_CHARS.search(query):
            # normalising strips & | ; etc. before matching, so check the text as typed: shell syntax in a
            # request never reaches a command line
            return {"status": "UNRESOLVED", "tier": None, "loose_candidates": [], "unsafe_value": query}
        return res

    def _resolve(self, query: str) -> Dict[str, Any]:
        q = normalize(query)
        if not q:
            return {"status": "UNRESOLVED", "tier": None, "loose_candidates": []}
        qb = _bare(q)

        # 1. exact
        for key in (q, qb):
            idx = self.exact.get(key)
            if idx:
                return self._decide(1, idx, None)

        # 1b. leading verb swapped for a curated synonym ("flush the dns cache" -> "clear the dns cache")
        syn = self._synonym(q)
        if syn:
            return syn

        # 2. alias + trailing value (only for commands with exactly ONE variable)
        for a in self._prefixes:
            # one-word aliases ("which", "start", "write") are real cmd.exe tools but also everyday verbs: never
            # allowed to swallow a sentence as their "value"
            if len(a.split()) < 2 or not (q.startswith(a + " ") or qb.startswith(a + " ")):
                continue
            rest = q[len(a):] if q.startswith(a + " ") else qb[len(a):]
            idx = [i for i in self.exact.get(a, []) if self._one_var(self.commands[i])]
            val = self._clean_value(rest)
            if idx and val and len(val.split()) <= 5:
                val = self._original_value(query, val)
                return self._safe(self._decide(2, idx, val), val)
            if idx:
                break

        # 3. verb ... noun bracket: first word + last word(s) of an alias, a value between them
        toks = qb.split()
        if len(toks) >= 3:
            for cut in (1, 2):
                head = " ".join(toks[:cut])
                for tail_n in (2, 1):
                    if len(toks) - cut - tail_n < 1:
                        continue
                    tail = " ".join(toks[-tail_n:])
                    mid = " ".join(toks[cut:-tail_n])
                    cand = []
                    for a, i in self.alias_list:
                        if a.startswith(head + " ") and a.endswith(" " + tail) and self._one_var(self.commands[i]):
                            if len(a.split()) == cut + tail_n:
                                cand.append(i)
                    val = self._clean_value(mid)
                    if cand and val and len(val.split()) <= 4:
                        val = self._original_value(query, val)
                        return self._safe(self._decide(3, cand, val), val)

        # 4. fuzzy
        pool = [a for L in range(len(q) - 3, len(q) + 4) for a, _ in self._by_len.get(L, [])]
        if len(q) >= 8 and pool:
            best = difflib.get_close_matches(q, pool, n=5, cutoff=0.9)
            if best:
                top = best[0]
                same = [i for a, i in self._by_len.get(len(top), []) if a == top]
                # a fuzzy hit never auto-picks a destructive command
                res = self._decide(4, same, None)
                if res and res["status"] == "RESOLVED" and (res["danger_level"] == "destructive" or FRAGMENT.search(res["syntax"])):
                    return self._many(4, same)
                if res:
                    return res

        return {"status": "UNRESOLVED", "tier": None, "loose_candidates": self.loose_search(q)}

    def _synonym(self, q: str) -> Optional[Dict[str, Any]]:
        first, _, rest = q.partition(" ")
        if not rest:
            return None
        hits: List[int] = []
        for cl in self.clusters:
            if first in cl:
                for v in cl - {first}:
                    for key in (f"{v} {rest}", _bare(f"{v} {rest}")):
                        hits += self.exact.get(key, [])
        res = self._decide(1, hits, None)
        if res and res["status"] == "RESOLVED" and (res["danger_level"] == "destructive" or FRAGMENT.search(res["syntax"])):
            return self._many(1, hits)       # a synonym guess never auto-picks a destructive command or a fragment
        return res

    @staticmethod
    def _original_value(query: str, val: str) -> str:
        """`val` was cut from the NORMALISED text (punctuation stripped), which turns notes.txt into notestxt.
        Give back the words as the person typed them."""
        want = _bare(normalize(val))
        words = query.split()
        for n in range(1, len(words) + 1):
            for i in range(0, len(words) - n + 1):
                chunk = " ".join(words[i:i + n])
                if _bare(normalize(chunk)) == want:
                    return chunk.strip(" \"'")
        return val

    @staticmethod
    def _path_like(v: str) -> bool:
        return len(v.split()) == 1 or bool(re.search(r"[\\/:]|\.\w", v))

    def _safe(self, res: Optional[Dict[str, Any]], val: str) -> Dict[str, Any]:
        """A value that carries shell syntax is never handed to a command line."""
        if res is None:
            return {"status": "UNRESOLVED", "tier": None, "loose_candidates": []}
        if res["status"] == "RESOLVED":
            if SHELL_CHARS.search(val):
                return {"status": "UNRESOLVED", "tier": None, "loose_candidates": [], "unsafe_value": val}
            var = (_vars(res["syntax"]) or [""])[0]
            if var in PATH_VARS and not self._path_like(val):
                return {"status": "UNRESOLVED", "tier": None, "loose_candidates": []}
        return res

    def loose_search(self, q: str, limit: int = 8) -> List[tuple]:
        words = {w for w in normalize(q).split() if w not in ARTICLES and len(w) > 2}
        if not words:
            return []
        scored: Dict[int, int] = {}
        for a, i in self.alias_list:
            n = len(words & set(a.split()))
            if n:
                scored[i] = max(scored.get(i, 0), n)
        top = sorted(scored, key=lambda i: (-scored[i], self.commands[i]["name"]))[:limit]
        return [self._row(i) for i in top]

    def verify_model_suggestion(self, command_name: str) -> Dict[str, Any]:
        i = self.by_name.get((command_name or "").lower())
        if i is None:
            return {"grounded": False}
        c = self.commands[i]
        return {"grounded": True, "syntax": c["syntax"], "danger_level": c["danger_level"],
                "requires_admin": c.get("requires_admin", False),
                "requires_confirmation": c.get("requires_confirmation", False)}
