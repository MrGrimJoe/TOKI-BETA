"""Latency benchmark. Cold = caches cleared before every call; warm = caches primed.
Python-level timing (perf_counter_ns) on THIS machine; trees are synthetic/simulated, so this measures
decision cost, not accuracy. Re-run on the target Windows box before quoting numbers."""
import statistics, sys, time, tracemalloc, resource
from toki_nav import Normalizer, parse, match, Memory
from toki_nav.sim import SettingsSim, synthetic_tree

def pct(xs, p):
    xs = sorted(xs); return xs[min(len(xs) - 1, int(len(xs) * p / 100))]

def timeit(fn, n=2000, pre=None):
    xs = []
    for _ in range(n):
        if pre: pre()
        t = time.perf_counter_ns(); fn(); xs.append((time.perf_counter_ns() - t) / 1000)
    return statistics.median(xs), pct(xs, 95), pct(xs, 99)

def fmt(name, r): print(f"  {name:<28}{r[0]:>10.1f}{r[1]:>10.1f}{r[2]:>10.1f}")

trees = {"small (Settings fixture)": SettingsSim().observe(), "medium (~300)": synthetic_tree(300), "large (~3000)": synthetic_tree(3000)}
text = "turn off app notifications"
mem = Memory(); phrase = parse(text).phrase_key
print("units: microseconds   columns: median  p95  p99\n")
for label, raw in trees.items():
    norm = Normalizer(); n_nodes = len(norm.normalize(raw))
    print(f"{label}: {n_nodes} nodes")
    fmt("parse", timeit(lambda: parse(text)))
    fmt("normalize COLD", timeit(lambda: norm.normalize(raw), n=300 if n_nodes > 1000 else 1000, pre=norm.clear))
    norm.normalize(raw)
    fmt("normalize WARM (cache hit)", timeit(lambda: norm.normalize(raw), n=300 if n_nodes > 1000 else 1000))
    tree = norm.normalize(raw); inst = parse(text)
    fmt("match (warm tree)", timeit(lambda: match.rank(tree, inst, None)))
    fmt("memory lookup", timeit(lambda: mem.lookup("a", phrase)))
    def total_warm():
        t = norm.normalize(raw); i = parse(text); h = mem.lookup("a", i.phrase_key); match.rank(t, i, h)
    def total_cold():
        t = norm.normalize(raw); i = parse(text); h = mem.lookup("a", i.phrase_key); match.rank(t, i, h)
    fmt("TOTAL decision WARM", timeit(total_warm, n=300 if n_nodes > 1000 else 1000))
    fmt("TOTAL decision COLD", timeit(total_cold, n=200 if n_nodes > 1000 else 1000, pre=norm.clear))
    print()
tracemalloc.start(); t = Normalizer().normalize(synthetic_tree(3000)); cur, peak = tracemalloc.get_traced_memory()
print(f"memory: tree index for {len(t)} nodes = {cur/1e6:.2f} MB (peak {peak/1e6:.2f} MB); process maxrss {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024:.0f} MB")
