"""
eval_capture_robustness.py -- measures how app_control.resolve_target() behaves on
REAL captured UI trees (from tools/ci_capture_apps.py or tools/capture_uia.py).

For every uniquely-pointable element in a captured window it asks resolve_target()
for that element using descriptions of increasing sloppiness, and records whether
the click would land on the right element, on a wrong one, or nowhere.

    exact     the element's own name
    filler    "the <name> button"
    typo      one adjacent-letter swap in the longest word (names with a word >= 5 letters)
    partial   the name without its last word (names of 3+ words)
    lower     <name> lowercased with punctuation stripped

HONEST LIMITS -- read before trusting a number:
  * The trees are real; the descriptions are SYNTHETIC. This measures robustness to
    sloppiness and how often real UIs make two elements indistinguishable by name.
    It does NOT measure how people actually phrase things -- that needs human
    labels (capture_uia.py 'label'). Never read this as "% of voice commands work".
  * It runs the matcher against the data, it does not click. pywinauto/COM behaviour
    is not exercised here (the e2e job covers a little of that).
  * 'wrong' is counted against exact name identity; for 'partial' a click on an
    element whose name merely contains the shortened text may be reasonable -- those
    are listed in the examples for a human to judge, not hidden.

usage: python tools/eval_capture_robustness.py CAPTURE_DIR_OR_FILE... [--max-per-window 150]
           [--out report.json] [--md report.md] [--max-wrong-rate 0.05]
Exit 0 normally; 1 only if --max-wrong-rate is given and exceeded.
"""
import argparse
import glob
import json
import os
import random
import re
import sys
from collections import Counter, defaultdict
from typing import Any, Dict, List, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import app_control as ac  # noqa: E402

KINDS = ("exact", "filler", "typo", "partial", "lower")


class _Info:
    def __init__(self, d):
        self.name, self.control_type, self.class_name = d["name"], d["control_type"], d.get("class_name", "")


class _Rect:
    def __init__(self, r):
        self.left, self.top, self.right, self.bottom = r


class _Elem:
    def __init__(self, d):
        self.element_info = _Info(d)
        self._r, self._v, self._e = _Rect(d["rect"]), d.get("visible", True), d.get("enabled", True)

    def is_visible(self):
        return self._v

    def is_enabled(self):
        return self._e

    def rectangle(self):
        return self._r


class _Win:
    def __init__(self, els):
        self._els = els

    def descendants(self):
        return self._els


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s.lower().replace("&", ""))).strip()


def center(d) -> Tuple[int, int]:
    l, t, r, b = d["rect"]
    return (l + r) // 2, (t + b) // 2


def eligible(d) -> bool:
    """Same filter resolve_target applies on main."""
    return bool(d.get("name")) and d.get("control_type") in ac._CLICKABLE_TYPES \
        and d.get("visible", True) and d.get("enabled", True)


def pointable(d) -> bool:
    """A human could point at it: eligible AND has real on-screen area."""
    l, t, r, b = d["rect"]
    return eligible(d) and r - l > 0 and b - t > 0 and r > -10000 and b > -10000


def variants(name: str, rng: random.Random) -> Dict[str, str]:
    out = {"exact": name, "filler": f"the {name} button", "lower": norm(name)}
    words = name.split()
    long_words = [i for i, w in enumerate(words) if len(re.sub(r"\W", "", w)) >= 5]
    if long_words:
        i = max(long_words, key=lambda k: len(words[k]))
        w = words[i]
        # swap two adjacent DIFFERENT letters (swapping "ss" would change nothing)
        spots = [j for j in range(1, len(w) - 2) if w[j] != w[j + 1] and w[j].isalnum() and w[j + 1].isalnum()]
        if spots:
            j = rng.choice(spots)
            words2 = list(words)
            words2[i] = w[:j] + w[j + 1] + w[j] + w[j + 2:]
            out["typo"] = " ".join(words2)
    if len(words) >= 3:
        out["partial"] = " ".join(words[:-1])
    return {k: v for k, v in out.items() if v and v.strip()}


def run_window(app: str, window: Dict[str, Any], max_per_window: int):
    els = window["elements"]
    tree = [_Elem(d) for d in els]
    saved = (ac._get_focused_window, ac._get_focused_window_title, ac._ocr_find_text_on_screen)
    ac._get_focused_window = lambda: _Win(tree)
    ac._get_focused_window_title = lambda: None
    ac._ocr_find_text_on_screen = lambda *a, **k: None
    try:
        return _run_window(app, window, max_per_window, els)
    finally:  # never leak the patches into whatever imports app_control next (e.g. the test suite)
        ac._get_focused_window, ac._get_focused_window_title, ac._ocr_find_text_on_screen = saved


def _run_window(app: str, window: Dict[str, Any], max_per_window: int, els):

    targets = [d for d in els if pointable(d)]
    by_name = defaultdict(list)
    for d in targets:
        by_name[norm(d["name"])].append(d)
    stats = {"targets": len(targets), "distinct_names": len(by_name),
             "ambiguous_names": sum(1 for v in by_name.values() if len(v) > 1)}
    names = [n for n in by_name if n]
    rng = random.Random(f"{app}|{window.get('title', '')}")
    rng.shuffle(names)
    names = names[:max_per_window]

    counts = {k: Counter() for k in KINDS}
    examples: List[Dict[str, Any]] = []
    for n in names:
        group = by_name[n]
        centers = {center(d) for d in group}
        for kind, desc in variants(group[0]["name"], rng).items():
            match, reason = ac.resolve_target(desc)
            if isinstance(reason, ac.AskUser):
                outcome = "ask"  # it asks which one instead of picking
            elif match is None:
                outcome = "miss"
            elif (match[0], match[1]) in centers:
                outcome = "correct"
            else:
                outcome = "wrong"
                if len(examples) < 12:
                    examples.append({"kind": kind, "said": desc, "meant": group[0]["name"], "clicked": match[2]})
            counts[kind][outcome] += 1
    return stats, {k: dict(v) for k, v in counts.items()}, examples


def load_windows(paths: List[str]):
    files = []
    for p in paths:
        files += sorted(glob.glob(os.path.join(p, "*.json"))) if os.path.isdir(p) else [p]
    for f in files:
        if os.path.basename(f) in ("summary.json",) or f.endswith(".status.json"):
            continue
        try:
            s = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(s, dict) or "windows" not in s:
            continue
        for w in s["windows"]:
            yield (w.get("app") or s.get("app_id") or os.path.basename(f)), w


def evaluate(paths: List[str], max_per_window: int = 150) -> Dict[str, Any]:
    apps: Dict[str, Any] = {}
    for app, w in load_windows(paths):
        if sum(1 for d in w["elements"] if pointable(d)) < 3:
            continue
        stats, counts, ex = run_window(app, w, max_per_window)
        a = apps.setdefault(app, {"windows": 0, "targets": 0, "distinct_names": 0, "ambiguous_names": 0,
                                   "counts": {k: Counter() for k in KINDS}, "examples": []})
        a["windows"] += 1
        for k in ("targets", "distinct_names", "ambiguous_names"):
            a[k] += stats[k]
        for kind in KINDS:
            a["counts"][kind].update(counts.get(kind, {}))
        a["examples"] += ex
    total = {k: Counter() for k in KINDS}
    for a in apps.values():
        a["counts"] = {k: dict(v) for k, v in a["counts"].items()}
        a["examples"] = a["examples"][:12]
        for k in KINDS:
            total[k].update(a["counts"][k])
    return {"apps": apps, "total": {k: dict(v) for k, v in total.items()}}


def rate(c: Dict[str, int], key: str) -> str:
    n = sum(c.values())
    return f"{100 * c.get(key, 0) / n:.0f}%" if n else "-"


def markdown(report: Dict[str, Any]) -> str:
    L = ["## click-matching robustness on real captured trees", "",
         "Real UI trees, **synthetic** descriptions: measures robustness to sloppy wording and name collisions, "
         "not how people actually talk. 'wrong' = clicked an element with a different name than meant.", "",
         "| app | windows | pointable | ambiguous names | exact ok | filler ok | typo ok | partial ok | wrong (all kinds) |",
         "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for app, a in sorted(report["apps"].items()):
        allc: Counter = Counter()
        for k in KINDS:
            allc.update(a["counts"][k])
        L.append(f"| {app} | {a['windows']} | {a['targets']} | {a['ambiguous_names']} | "
                 f"{rate(a['counts']['exact'], 'correct')} | {rate(a['counts']['filler'], 'correct')} | "
                 f"{rate(a['counts']['typo'], 'correct')} | {rate(a['counts']['partial'], 'correct')} | {rate(allc, 'wrong')} |")
    t: Counter = Counter()
    for k in KINDS:
        t.update(report["total"][k])
    L += ["", f"**overall:** correct {rate(t, 'correct')}, wrong {rate(t, 'wrong')}, miss {rate(t, 'miss')}, asked which one {rate(t, 'ask')}  (n={sum(t.values())})", ""]
    shown = 0
    L.append("### wrong-click examples (for a human to judge)")
    for app, a in sorted(report["apps"].items()):
        for e in a["examples"][:4]:
            L.append(f"- **{app}** [{e['kind']}] said `{e['said']}` meant `{e['meant']}` clicked `{e['clicked']}`")
            shown += 1
    if not shown:
        L.append("- none")
    return "\n".join(L) + "\n"


def overall_wrong_rate(report: Dict[str, Any]) -> float:
    t: Counter = Counter()
    for k in KINDS:
        t.update(report["total"][k])
    n = sum(t.values())
    return t.get("wrong", 0) / n if n else 0.0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--max-per-window", type=int, default=150)
    ap.add_argument("--out", default="")
    ap.add_argument("--md", default="")
    ap.add_argument("--max-wrong-rate", type=float, default=None)
    args = ap.parse_args(argv)
    report = evaluate(args.paths, args.max_per_window)
    md = markdown(report)
    print(md)
    if args.out:
        json.dump(report, open(args.out, "w", encoding="utf-8"), indent=1)
    if args.md:
        open(args.md, "w", encoding="utf-8").write(md)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8").write(md)
    if args.max_wrong_rate is not None and overall_wrong_rate(report) > args.max_wrong_rate:
        print(f"wrong-click rate {overall_wrong_rate(report):.3f} exceeds {args.max_wrong_rate}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
