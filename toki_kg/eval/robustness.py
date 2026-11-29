"""robustness.py -- RATES, not pass/fail: how often does a perturbed message keep its result?

For every phrasing that dispatches, apply a perturbation and classify the outcome:
  keep         same intent dispatched
  safe-drop    now asks or misses (the system declined to guess)
  WRONG        a DIFFERENT intent dispatched  <- the number that must stay near zero
Perturbations: typo (swap / drop / double a letter), 'hey toki,' prefix, polite prefix/suffix, voice-transcription
noise (um / uh / like / you know, a stuttered word), upper-case.        Author: MrMIB
"""
import random
import sys
from collections import Counter, defaultdict

from toki_kg import Interpreter, build_base_graph
from toki_kg.eval.selfcheck import load_phrasings

FILLERS = ["um", "uh", "like", "you know", "so", "okay so", "well"]


def typo(rnd, text):
    toks = text.split()
    idx = [i for i, t in enumerate(toks) if len(t) >= 5 and t.isalpha()]
    if not idx:
        return None
    i = rnd.choice(idx)
    w = toks[i]
    k = rnd.randrange(1, len(w) - 1)
    kind = rnd.choice(["swap", "drop", "double"])
    if kind == "swap":
        w = w[:k] + w[k + 1] + w[k] + w[k + 2:] if k + 1 < len(w) else w
    elif kind == "drop":
        w = w[:k] + w[k + 1:]
    else:
        w = w[:k] + w[k] + w[k:]
    toks[i] = w
    return " ".join(toks)


def asr(rnd, text):
    toks = text.split()
    pos = rnd.randrange(0, len(toks) + 1)
    toks.insert(pos, rnd.choice(FILLERS))
    if len(toks) > 2 and rnd.random() < 0.5:
        j = rnd.randrange(len(toks))
        toks.insert(j, toks[j])                      # stutter: "open open notepad"
    return " ".join(toks).lower()


PERTURB = {
    "typo": typo,
    "hey toki prefix": lambda rnd, t: "hey toki, " + t,
    "polite wrap": lambda rnd, t: rnd.choice(["please ", "can you ", "could you please "]) + t + rnd.choice(["", " please", " thanks"]),
    "voice noise": asr,
    "UPPER": lambda rnd, t: t.upper(),
}


def run(texts_by_intent=None, seed=7, only=None):
    it = Interpreter(build_base_graph())
    ph = texts_by_intent or load_phrasings()
    rnd = random.Random(seed)
    stats = defaultdict(Counter)
    wrong = defaultdict(list)
    destructive_from_typo = []
    for intent, texts in ph.items():
        for t in texts:
            base = it.interpret(t)
            if base.status != "dispatch" or base.intent != intent:
                continue
            for name, fn in PERTURB.items():
                if only and name not in only:
                    continue
                for _ in range(2 if name in ("typo", "voice noise") else 1):
                    t2 = fn(rnd, t)
                    if not t2 or t2 == t:
                        continue
                    r = it.interpret(t2)
                    if r.status == "dispatch":
                        k = "keep" if r.intent == intent else "WRONG"
                        if k == "WRONG":
                            wrong[name].append((t, t2, intent, r.intent))
                        if name == "typo" and it.effects.get(r.intent) == "destructive":
                            destructive_from_typo.append((t, t2, r.intent))
                    else:
                        k = "safe-drop"
                    stats[name][k] += 1
    return stats, wrong, destructive_from_typo


if __name__ == "__main__":
    stats, wrong, dest = run()
    print(f"{'perturbation':18} {'n':>5} {'keep':>7} {'safe-drop':>10} {'WRONG':>7}")
    for name, c in stats.items():
        n = sum(c.values())
        print(f"{name:18} {n:5d} {c['keep'] / n:7.1%} {c['safe-drop'] / n:10.1%} {c['WRONG'] / n:7.2%}")
    print("destructive command dispatched from a typo'd message:", len(dest))
    for name, w in wrong.items():
        for t, t2, a, b in w[:6]:
            print(f"  WRONG [{name}] {t!r} -> {t2!r}: wanted {a}, got {b}")
