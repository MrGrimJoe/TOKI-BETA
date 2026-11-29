"""Grid-search the global thresholds on the DEV set only, with a safety-weighted cost."""
import itertools, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from toki_kg import Interpreter, build_base_graph
from toki_kg.engine import Params
from toki_kg.eval.run_eval import dev_sets, new_router, score

pos, neg = dev_sets()
g = build_base_graph()
best = []
for td, ts, mg, sg in itertools.product([0.5, 0.55, 0.6, 0.65], [0.4, 0.45, 0.5], [0.06, 0.08, 0.10, 0.14], [0.15, 0.25]):
    it = Interpreter(g, params=Params(theta_dispatch=td, theta_struct=ts, margin=mg, struct_gap=sg))
    c, nfp, _ = score(new_router(it), pos, neg)
    cost = c["miss"] * 1.0 + c["asked"] * 0.4 + c["asked-wrong"] * 1.0 + c["WRONG"] * 6 + len(nfp) * 6
    best.append((cost, td, ts, mg, sg, c["correct"], c["asked"], c["miss"], c["WRONG"], len(nfp)))
best.sort()
print("cost  theta_d theta_s margin struct_gap | correct asked miss WRONG falsedisp")
for r in best[:8]:
    print(f"{r[0]:5.1f}  {r[1]:.2f}   {r[2]:.2f}   {r[3]:.2f}   {r[4]:.2f}       | {r[5]:3} {r[6]:3} {r[7]:3} {r[8]:3} {r[9]:3}")
