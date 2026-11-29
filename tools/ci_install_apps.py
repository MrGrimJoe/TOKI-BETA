"""
ci_install_apps.py -- installs the 'choco' apps listed in tools/ci_apps.json on a
Windows runner (Chocolatey is preinstalled on GitHub's windows images).

One failed install never stops the rest: every package is tried, the outcome is
printed, and the script exits 0 as long as it ran. The capture step later reports
any app whose executable is missing, so a bad package name shows up as a
'skipped: exe not found' row (fix = edit tools/ci_apps.json), not a red build.

usage: python tools/ci_install_apps.py [--heavy] [--only id,id]
"""
import argparse
import json
import os
import subprocess
import sys
import time


def packages(manifest: dict, heavy: bool, only: set) -> list:
    out = []
    for app in manifest["apps"]:
        if app.get("group") != "choco" or not app.get("choco"):
            continue
        if only and app["id"] not in only:
            continue
        if app.get("heavy") and not heavy:
            continue
        out.append((app["id"], app["choco"]))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "ci_apps.json"))
    ap.add_argument("--heavy", action="store_true", help="also install apps marked heavy (LibreOffice)")
    ap.add_argument("--only", default="", help="comma-separated app ids")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    manifest = json.load(open(args.manifest, encoding="utf-8"))
    only = {x.strip() for x in args.only.split(",") if x.strip()}
    todo = packages(manifest, args.heavy, only)
    print(f"installing {len(todo)} package(s): {', '.join(p for _, p in todo) or '-'}")
    for app_id, pkg in todo:
        cmd = ["choco", "install", pkg, "-y", "--no-progress", "--limit-output"]
        if args.dry_run:
            print("DRY:", " ".join(cmd))
            continue
        t0 = time.time()
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
            # choco: 0 = ok, 1641/3010 = ok but reboot pending
            ok = r.returncode in (0, 1641, 3010)
            print(f"[{'ok' if ok else 'FAIL'}] {app_id} ({pkg}) exit={r.returncode} {time.time() - t0:.0f}s")
            if not ok:
                print((r.stdout or "")[-1500:])
                print((r.stderr or "")[-1500:])
        except Exception as e:
            print(f"[FAIL] {app_id} ({pkg}) {type(e).__name__}: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
