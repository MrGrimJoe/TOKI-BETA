"""
user.py -- the personal overlay: what TOKI has learned about ONE user.

Kept strictly apart from the base graph (build.py). The base graph is
curated, shipped and read-only; this overlay is learned, local, resettable
and exportable. Learning is plain counting with exponential time decay and
Laplace smoothing, so every number can be explained in one sentence, and
nothing is ever learned from silence -- only from explicit signals (the
user answered a clarifying question, accepted or rejected a result).

Hard invariants (enforced in engine.py, tested in tests/test_toki_kg.py):
  1. The overlay can never change a command's danger/effect or bypass the
     confirmation gate or sandbox. It only nudges ranking.
  2. A learned boost is capped, and can never override a FORBIDS veto.
  3. Positive learned boosts apply only to read/create commands. Rejections
     (negative evidence) apply to everything, because that direction is safe.
  4. Everything is inspectable (summary()) and erasable (reset()).

Storage is stdlib sqlite3: one file, no server, no extra dependency.

Author: MrMIB
"""
import json
import os
import sqlite3
import threading
import time
from typing import Callable, Dict, Iterable, List, Optional, Tuple

DAY = 86400.0


def _locked(fn):
    """Serialise a UserModel method on the instance lock (sqlite3 connections are shared between threads)."""
    import functools

    @functools.wraps(fn)
    def wrapper(self, *a, **k):
        with self._lock:
            return fn(self, *a, **k)
    return wrapper


class UserModel:
    MAX_EPISODES = 2000            # newest kept
    COMPACT_EVERY = 200            # writes between compaction checks
    MAX_EVIDENCE_ROWS = 4000       # above this, old rows for the same (word, intent, sign) are merged

    def __init__(self, path: str = ":memory:", half_life_days: float = 45.0,
                 clock: Callable[[], float] = time.time) -> None:
        self.path = path
        self.half_life = half_life_days * DAY
        self.clock = clock
        self._lock = threading.RLock()          # one connection, shared by threads, serialised by this lock
        self._cache: dict = {}
        self._writes = 0
        self.recovered_from: Optional[str] = None
        try:
            self._open()
        except sqlite3.DatabaseError:
            # a corrupt / truncated / non-database file must never crash startup: quarantine it and start clean
            try:
                self.db.close()
            except Exception:
                pass
            if path != ":memory:" and os.path.exists(path):
                self.recovered_from = f"{path}.corrupt-{int(time.time())}"
                os.replace(path, self.recovered_from)
            self._open()

    def _open(self) -> None:
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS evidence(ts REAL, word TEXT, intent TEXT, w REAL);
            CREATE INDEX IF NOT EXISTS ev_wi ON evidence(word, intent);
            CREATE TABLE IF NOT EXISTS episodes(ts REAL, text TEXT, intent TEXT, outcome TEXT, slots TEXT);
            CREATE TABLE IF NOT EXISTS entities(kind TEXT, name TEXT, count REAL, last_ts REAL,
                                                PRIMARY KEY(kind, name));
            CREATE TABLE IF NOT EXISTS aliases(nick TEXT PRIMARY KEY, kind TEXT, name TEXT);
            CREATE TABLE IF NOT EXISTS seq(prev TEXT, intent TEXT, count REAL, PRIMARY KEY(prev, intent));
        """)
        self.db.execute("SELECT count(*) FROM evidence").fetchone()      # touches the file: raises if it is not a database

    def _compact(self) -> None:
        """Keep the database bounded: newest episodes only; old evidence rows merged per (word, intent, sign)."""
        with self._lock:
            self.db.execute("DELETE FROM episodes WHERE rowid NOT IN (SELECT rowid FROM episodes ORDER BY ts DESC LIMIT ?)",
                            (self.MAX_EPISODES,))
            n = self.db.execute("SELECT count(*) FROM evidence").fetchone()[0]
            if n > self.MAX_EVIDENCE_ROWS:
                cutoff = self.clock() - DAY
                rows = self.db.execute("SELECT word, intent, w>0, sum(ts*abs(w))/sum(abs(w)), sum(w), count(*) "
                                       "FROM evidence WHERE ts < ? GROUP BY word, intent, w>0 HAVING count(*) > 1",
                                       (cutoff,)).fetchall()
                for word, intent, pos, mts, total, _ in rows:
                    self.db.execute("DELETE FROM evidence WHERE word=? AND intent=? AND (w>0)=? AND ts<?",
                                    (word, intent, pos, cutoff))
                    self.db.execute("INSERT INTO evidence VALUES (?,?,?,?)", (mts, word, intent, total))
            n = self.db.execute("SELECT count(*) FROM evidence").fetchone()[0]
            if n > self.MAX_EVIDENCE_ROWS:                    # hard cap: a burst of same-day writes cannot grow it forever
                self.db.execute("DELETE FROM evidence WHERE rowid NOT IN "
                                "(SELECT rowid FROM evidence ORDER BY ts DESC, rowid DESC LIMIT ?)", (self.MAX_EVIDENCE_ROWS,))
            self.db.commit()
            self._cache.clear()

    def _wrote(self) -> None:
        self._writes += 1
        self._cache.clear()
        if self._writes % self.COMPACT_EVERY == 0:
            self._compact()

    # -- evidence: word -> intent ------------------------------------------
    def add_evidence(self, words: Iterable[str], intent: str, w: float) -> None:
        with self._lock:
            now = self.clock()
            self.db.executemany("INSERT INTO evidence VALUES (?,?,?,?)",
                                [(now, word, intent, w) for word in set(words)])
            self.db.commit()
            self._wrote()

    def word_affinity(self, word: str, intent: str) -> float:
        """Smoothed, time-decayed agreement in (-1, 1) that `word` means `intent` for this user.
        Cached per (word, intent, hour) and invalidated by any write: interpretation no longer queries SQLite per candidate."""
        now = self.clock()
        key = (word, intent, int(now // 3600))
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        pos = neg = 0.0
        with self._lock:
            rows = self.db.execute("SELECT ts, w FROM evidence WHERE word=? AND intent=?", (word, intent)).fetchall()
        for ts, w in rows:
            decay = 0.5 ** ((now - ts) / self.half_life)
            if w > 0:
                pos += w * decay
            else:
                neg += -w * decay
        val = (pos - neg) / (pos + neg + 3.0)
        self._cache[key] = val
        return val

    def raw_counts(self, word: str, intent: str) -> Tuple[float, float]:
        pos = neg = 0.0
        with self._lock:
            rows = self.db.execute("SELECT w FROM evidence WHERE word=? AND intent=?", (word, intent)).fetchall()
        for (w,) in rows:
            if w > 0:
                pos += w
            else:
                neg += -w
        return pos, neg

    # -- episodes ----------------------------------------------------------
    @_locked
    def record_episode(self, text: str, intent: Optional[str], outcome: str,
                       slots: Optional[dict] = None) -> None:
        self.db.execute("INSERT INTO episodes VALUES (?,?,?,?,?)",
                        (self.clock(), text, intent, outcome, json.dumps(slots or {})))
        self.db.commit()
        self._wrote()

    @_locked
    def last_intent(self) -> Optional[str]:
        row = self.db.execute(
            "SELECT intent FROM episodes WHERE intent IS NOT NULL AND outcome IN ('executed','confirmed','accepted') "
            "ORDER BY ts DESC LIMIT 1").fetchone()
        return row[0] if row else None

    # -- sequences ---------------------------------------------------------
    @_locked
    def record_sequence(self, prev: Optional[str], intent: str) -> None:
        if not prev:
            return
        self.db.execute("INSERT INTO seq VALUES (?,?,1) ON CONFLICT(prev,intent) DO UPDATE SET count=count+1",
                        (prev, intent))
        self.db.commit()

    @_locked
    def sequence_prior(self, prev: Optional[str], intent: str) -> float:
        """P(intent | prev), smoothed; 0 if nothing is known about `prev`."""
        if not prev:
            return 0.0
        total = self.db.execute("SELECT COALESCE(SUM(count),0) FROM seq WHERE prev=?", (prev,)).fetchone()[0]
        if total < 3:
            return 0.0
        row = self.db.execute("SELECT count FROM seq WHERE prev=? AND intent=?", (prev, intent)).fetchone()
        return (row[0] if row else 0.0) / total

    # -- entities and aliases ----------------------------------------------
    @_locked
    def touch_entity(self, kind: str, name: str) -> None:
        name = name.lower()
        self.db.execute(
            "INSERT INTO entities VALUES (?,?,1,?) ON CONFLICT(kind,name) DO UPDATE SET count=count+1, last_ts=?",
            (kind, name, self.clock(), self.clock()))
        self.db.commit()

    @_locked
    def entities(self, kind: str, min_count: float = 1.0) -> List[str]:
        return [r[0] for r in self.db.execute(
            "SELECT name FROM entities WHERE kind=? AND count>=? ORDER BY count DESC, last_ts DESC", (kind, min_count))]

    @_locked
    def set_alias(self, nick: str, kind: str, name: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO aliases VALUES (?,?,?)", (nick.lower(), kind, name))
        self.db.commit()

    @_locked
    def delete_alias(self, nick: str) -> bool:
        cur = self.db.execute("DELETE FROM aliases WHERE nick=? AND kind='slang'", (nick.lower(),))
        self.db.commit()
        return cur.rowcount > 0

    @_locked
    def slang(self) -> Dict[str, str]:
        return {r[0]: r[1] for r in self.db.execute("SELECT nick, name FROM aliases WHERE kind='slang'")}

    @_locked
    def resolve_alias(self, nick: str) -> Optional[Tuple[str, str]]:
        row = self.db.execute("SELECT kind, name FROM aliases WHERE nick=?", (nick.lower(),)).fetchone()
        return (row[0], row[1]) if row else None

    # -- transparency and control -------------------------------------------
    @_locked
    def learned_words(self, min_net: float = 2.0) -> List[Tuple[str, str, float, float]]:
        out = []
        for word, intent in self.db.execute("SELECT DISTINCT word, intent FROM evidence"):
            pos, neg = self.raw_counts(word, intent)
            if pos - neg >= min_net:
                out.append((word, intent, pos, neg))
        return sorted(out, key=lambda r: -(r[2] - r[3]))

    @_locked
    def summary(self) -> str:
        lines = ["What TOKI has learned about you:"]
        for word, intent, pos, neg in self.learned_words():
            lines.append(f"  '{word}' -> {intent}   ({int(pos)} confirmations, {int(neg)} rejections)")
        for kind in ("app", "path"):
            names = self.entities(kind, 2)
            if names:
                lines.append(f"  frequent {kind}s: {', '.join(names[:8])}")
        if len(lines) == 1:
            lines.append("  (nothing yet)")
        return "\n".join(lines)

    @_locked
    def export(self) -> dict:
        q = lambda sql: [list(r) for r in self.db.execute(sql)]
        return {t: q(f"SELECT * FROM {t}") for t in ("evidence", "episodes", "entities", "aliases", "seq")}

    @_locked
    def reset(self) -> None:
        for t in ("evidence", "episodes", "entities", "aliases", "seq"):
            self.db.execute(f"DELETE FROM {t}")
        self.db.commit()


class Session:
    """Short-term discourse state: what "it"/"that" most likely refers to."""

    def __init__(self, clock: Callable[[], float] = time.time, max_age_s: float = 600.0) -> None:
        self.clock = clock
        self.max_age = max_age_s
        self._recent: List[Tuple[float, str, str]] = []   # (ts, kind, value)

    def touch(self, kind: str, value: str) -> None:
        self._recent.append((self.clock(), kind, value))
        self._recent = self._recent[-20:]

    def resolve(self, kind: Optional[str] = None) -> Optional[str]:
        now = self.clock()
        for ts, k, v in reversed(self._recent):
            if now - ts > self.max_age:
                break
            if kind is None or k == kind:
                return v
        return None
