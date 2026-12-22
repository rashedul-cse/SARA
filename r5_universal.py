"""Table 'universal' (exact against universal greedy) under API feasibility: compare.py with roleRef-changing
overwrites removed from the candidate set. Writes results_r4/universal_feasible/loss_plans.csv and summary.txt."""
import os, sys, contextlib, io
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path[:0] = [HERE, os.path.join(HERE, "model")]
import planner, ext, compare
_orig = planner.candidates
def feasible(B, X, allow_overwrite, overwrite_keys=None):
    return [k for k in _orig(B, X, allow_overwrite, overwrite_keys) if not ext.roleref_change(B, X, k)]
planner.candidates = feasible
out = os.path.join(HERE, "results_r4", "universal_feasible"); os.makedirs(out, exist_ok=True); os.chdir(out)
buf = io.StringIO()
with contextlib.redirect_stdout(buf): compare.main()
open("summary.txt", "w").write(buf.getvalue()); print(buf.getvalue())
