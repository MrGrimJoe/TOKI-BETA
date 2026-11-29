"""
Compare a pytest run (output saved with -rfE) against tests/ci_known_failures.txt.

Exit 1 when
  * a test failed/errored that is not in the known list (a regression), or
  * the run looks truncated: no pytest summary line, fewer than --min-tests tests ran, or the junit file is missing/empty
    (a crash, a collection abort or a half-finished run must never read as "no new failures").
Known failures that now pass are reported, not failed, so the list can be trimmed.

usage: python .github/scripts/check_failures.py pytest_output.txt tests/ci_known_failures.txt [--min-tests N] [--junit junit.xml]
"""
import argparse
import os
import re
import sys


def ids(path):
    out = set()
    for line in open(path, encoding="utf-8", errors="replace"):
        m = re.match(r"^(FAILED|ERROR) (\S+)", line)
        if m:
            out.add(f"{m.group(1)} {m.group(2)}")
    return out


def counts(text):
    """{'passed': n, 'failed': n, ...} from pytest's final summary line."""
    last = [l for l in text.splitlines() if re.search(r"\b\d+ (passed|failed|error)", l) and " in " in l]
    return {k: int(v) for v, k in re.findall(r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed)", last[-1])} if last else {}


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("output")
    ap.add_argument("known")
    ap.add_argument("--min-tests", type=int, default=1900)
    ap.add_argument("--junit")
    a = ap.parse_args(argv)
    text = open(a.output, encoding="utf-8", errors="replace").read()
    c = counts(text)
    if not c.get("passed"):
        print("pytest did not reach its summary line (crash or collection abort):")
        print("\n".join(text.splitlines()[-40:]))
        return 1
    ran = sum(c.get(k, 0) for k in ("passed", "failed", "error", "errors"))
    if ran < a.min_tests:
        print(f"only {ran} tests ran (expected at least {a.min_tests}): the run looks truncated")
        return 1
    if a.junit and (not os.path.exists(a.junit) or os.path.getsize(a.junit) < 1000):
        print(f"junit file {a.junit} is missing or empty: the run looks truncated")
        return 1
    seen, known = ids(a.output), ids(a.known)
    new = sorted(seen - known)
    fixed = sorted(known - seen)
    print(f"{ran} tests ran, {len(seen)} failing/erroring, {len(known)} known")
    if fixed:
        print("\nknown failures that now pass (remove them from tests/ci_known_failures.txt):")
        print("\n".join("  " + x for x in fixed))
    if new:
        print("\nNEW failures (regressions):")
        print("\n".join("  " + x for x in new))
        return 1
    print("no new failures")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
