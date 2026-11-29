"""Persistent correction memory (SQLite) + raw interaction log (JSONL).

Trust model (corrections are NOT blindly trusted):
  provisional : 1 explicit correction. Used only for the exact same phrase in the same app.
  verified    : >=2 consistent corrections, or 1 correction + >=2 later verified successes.
                Used for fuzzy phrase retrieval and exported as training examples.
Every correction is validated against the preserved observation before it is stored.
A phrase corrected to two different targets keeps both; the one with fewer votes loses.
Rows are capped per app (provisional rows are evicted first) so learning data is bounded.
"""
from __future__ import annotations
import json, os, sqlite3, time

SCHEMA = """
CREATE TABLE IF NOT EXISTS alias(
  app TEXT, phrase TEXT, ckey TEXT, pkey TEXT, name TEXT,
  corrections INTEGER DEFAULT 0, successes INTEGER DEFAULT 0, rejects INTEGER DEFAULT 0,
  created REAL, used REAL, PRIMARY KEY(app, phrase, ckey, pkey));
CREATE TABLE IF NOT EXISTS correction(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, app TEXT, window TEXT, run_id TEXT,
  phrase TEXT, instruction TEXT, wrong_ckey TEXT, right_ckey TEXT, right_pkey TEXT, status TEXT);
CREATE INDEX IF NOT EXISTS ix_alias_app ON alias(app, phrase);
"""
MAX_ALIAS_PER_APP = 500


class Memory:
    def __init__(self, path=":memory:", log_dir=None):
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)
        self.log_path = os.path.join(log_dir, "interactions.jsonl") if log_dir else None
        if log_dir:
            os.makedirs(log_dir, exist_ok=True)
        self._cache: dict[tuple, list] = {}
        self._inv: dict[tuple, set] = {}
        self._load()

    # ---- cache -----------------------------------------------------------
    def _load(self):
        self._cache.clear(); self._inv.clear()
        for row in self.db.execute("SELECT app,phrase,ckey,pkey,name,corrections,successes,rejects FROM alias"):
            app, phrase = row[0], row[1]
            self._cache.setdefault((app, phrase), []).append(row[2:])
            for tok in phrase.split():
                self._inv.setdefault((app, tok), set()).add(phrase)

    @staticmethod
    def _verified(corr, succ):
        return corr >= 2 or (corr >= 1 and succ >= 2)

    # ---- lookup (hot path: dict only, no SQL) -------------------------------
    def lookup(self, app: str, phrase: str):
        """-> {(ckey,pkey): (trust 0..1, name)} for this phrase."""
        out = {}
        exact = self._cache.get((app, phrase), ())
        for ckey, pkey, name, corr, succ, rej in exact:
            net = corr + succ * 0.5 - rej
            if net <= 0:
                continue
            ver = self._verified(corr, succ)
            trust = 0.95 if ver else 0.6
            if len(exact) > 1:                       # conflicting corrections: scale by vote share
                tot = sum(max(0.0, r[3] + r[4] * 0.5 - r[5]) for r in exact) or 1
                trust *= net / tot
            out[(ckey, pkey)] = (trust, name)
        if not out and phrase:                         # fuzzy retrieval: verified aliases only
            ptoks = set(phrase.split())
            cands = set()
            for t in ptoks:
                cands |= self._inv.get((app, t), set())
            for ph in cands:
                if ph == phrase:
                    continue
                o = set(ph.split())
                j = len(ptoks & o) / len(ptoks | o)
                if j < 0.6:
                    continue
                for ckey, pkey, name, corr, succ, rej in self._cache[(app, ph)]:
                    if self._verified(corr, succ) and corr + succ * 0.5 - rej > 0:
                        out[(ckey, pkey)] = (max(out.get((ckey, pkey), (0,))[0], 0.9 * j), name)
        return out

    # ---- writes ------------------------------------------------------------
    def add_correction(self, *, app, window, run_id, phrase, instruction, wrong_ckey, right_ckey, right_pkey, right_name):
        now = time.time()
        cur = self.db.execute(
            "UPDATE alias SET corrections=corrections+1, used=? WHERE app=? AND phrase=? AND ckey=? AND pkey=?",
            (now, app, phrase, right_ckey, right_pkey))
        if cur.rowcount == 0:
            self.db.execute("INSERT INTO alias(app,phrase,ckey,pkey,name,corrections,created,used) VALUES(?,?,?,?,?,1,?,?)",
                            (app, phrase, right_ckey, right_pkey, right_name, now, now))
        if wrong_ckey:   # the rejected prediction is a vote against that target for this phrase
            cur = self.db.execute("UPDATE alias SET rejects=rejects+1 WHERE app=? AND phrase=? AND ckey=?",
                                  (app, phrase, wrong_ckey))
        self.db.execute("INSERT INTO correction(ts,app,window,run_id,phrase,instruction,wrong_ckey,right_ckey,right_pkey,status) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (now, app, window, run_id, phrase, instruction, wrong_ckey, right_ckey, right_pkey, "recorded"))
        self._prune(app)
        self.db.commit(); self._load()

    def add_success(self, app, phrase, ckey, pkey):
        self.db.execute("UPDATE alias SET successes=successes+1, used=? WHERE app=? AND phrase=? AND ckey=? AND pkey=?",
                        (time.time(), app, phrase, ckey, pkey))
        self.db.commit(); self._load()

    def add_reject(self, app, phrase, ckey):
        self.db.execute("UPDATE alias SET rejects=rejects+1 WHERE app=? AND phrase=? AND ckey=?", (app, phrase, ckey))
        self.db.commit(); self._load()

    def _prune(self, app):
        n = self.db.execute("SELECT COUNT(*) FROM alias WHERE app=?", (app,)).fetchone()[0]
        if n > MAX_ALIAS_PER_APP:
            self.db.execute("DELETE FROM alias WHERE rowid IN (SELECT rowid FROM alias WHERE app=? "
                            "ORDER BY (corrections>=2) ASC, used ASC LIMIT ?)", (app, n - MAX_ALIAS_PER_APP))

    # ---- raw interaction log ------------------------------------------------
    def log(self, record: dict):
        if not self.log_path:
            return
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")

    def load_record(self, run_id: str):
        if not self.log_path or not os.path.exists(self.log_path):
            return None
        found = None
        with open(self.log_path, encoding="utf-8") as f:
            for line in f:
                if run_id in line[:80]:
                    r = json.loads(line)
                    if r.get("run_id") == run_id:
                        found = r
        return found

    # ---- training export (verified only) -------------------------------------
    def export_training(self, path):
        n = 0
        with open(path, "w", encoding="utf-8") as f:
            for app, phrase, ckey, pkey, name, corr, succ, rej in self.db.execute(
                    "SELECT app,phrase,ckey,pkey,name,corrections,successes,rejects FROM alias"):
                if self._verified(corr, succ) and corr + succ * 0.5 - rej > 0:
                    f.write(json.dumps({"app": app, "phrase": phrase, "target_ckey": ckey, "parent_ckey": pkey,
                                        "target_name": name, "corrections": corr, "successes": succ}) + "\n")
                    n += 1
        return n

    def stats(self):
        return {"alias_rows": self.db.execute("SELECT COUNT(*) FROM alias").fetchone()[0],
                "corrections": self.db.execute("SELECT COUNT(*) FROM correction").fetchone()[0]}
