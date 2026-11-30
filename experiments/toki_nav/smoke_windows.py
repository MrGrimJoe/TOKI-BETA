"""First run of the Windows driver against real apps. Meant for a throwaway CI runner: it clicks and types.

Prints what happened; exits 1 only if something raised. Read the output, don't trust the exit code alone."""
import subprocess
import sys
import time
import traceback
from collections import Counter

from toki_nav import Engine, Normalizer
from toki_nav.collect_windows import PywinautoDriver

TYPED = "hello from toki nav"
APPS = [
    ("notepad.exe", r".*Notepad$", ["close the sidebar", "open the store", f'type "{TYPED}" in the text editor',
                                    "click file", "close notepad"]),
    ("calc.exe", r"^Calculator$", ["click seven", "click plus", "close the history panel", "close calculator"]),
    ("mspaint.exe", r".*Paint$", ["close the tab", "open the file menu", "close paint"]),
]


def walk(node):
    yield node
    for child in node.get("children", ()):
        yield from walk(child)


def run(exe, title, instructions):
    print(f"\n=== {exe}", flush=True)
    proc = subprocess.Popen([exe])
    failed = False
    try:
        time.sleep(8)
        driver = PywinautoDriver(title)
        started = time.time()
        raw = driver.observe()
        took = time.time() - started
        if raw is None:
            print(f"no window matched {title!r}")
            return True
        nodes = list(walk(raw))
        print(f"observe: {len(nodes)} nodes in {took:.2f}s; window {raw['name']!r}")
        print("types:", Counter(n["type"] for n in nodes).most_common(10))
        print("sample:", [(n["type"], n["name"]) for n in nodes if n["name"]][:30])
        started = time.time()
        Normalizer().normalize(raw, exe)
        print(f"normalize: {(time.time() - started) * 1000:.1f}ms")
        engine = Engine(driver, app=exe)
        for text in instructions:
            started = time.time()
            try:
                r = engine.run(text)
                print(f"{text!r}: {r.status} | {r.message} | {time.time() - started:.2f}s")
                for step in r.steps:
                    print("     ", {k: step[k] for k in ("action", "target", "verified") if k in step})
                if r.alternatives:
                    print("      alternatives:", r.alternatives[:5])
                if "type " in text:
                    after = driver.observe()
                    print("      text now in a field:", any(TYPED in (n.get("value") or "") for n in walk(after or {"type": ""})))
            except Exception:
                failed = True
                print(f"{text!r}: raised")
                traceback.print_exc()
            time.sleep(1.5)
        print("window still open:", driver.observe() is not None)
    except Exception:
        failed = True
        traceback.print_exc()
    finally:
        for image in {exe, "CalculatorApp.exe", "win32calc.exe"}:
            subprocess.run(["taskkill", "/F", "/T", "/IM", image], capture_output=True)
        proc.kill()
    return failed


if __name__ == "__main__":
    results = [run(*app) for app in APPS]
    sys.exit(1 if any(results) else 0)
