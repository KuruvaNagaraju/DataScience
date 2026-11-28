"""Stdlib-only runner (no pytest needed):  python tests/run_tests.py"""
import sys
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import checks as c  # noqa: E402

jobs = [(x["id"] + " " + x["question"][:70], (lambda x=x: c.run_case(x))) for x in c.CASES]
jobs += [("interpretation_is_stated", c.interpretation_is_stated), ("pp_vs_relative_differ", c.pp_vs_relative_differ),
         ("runrate_and_historical_not_mixed", c.runrate_and_historical_not_mixed), ("deterministic", c.deterministic),
         ("schema_drift_is_refused", lambda: c.schema_drift_is_refused(Path(tempfile.mkdtemp()))),
         ("llm_planner_is_validated_and_optional", c.llm_planner_is_validated_and_optional)]
fail = 0
for name, fn in jobs:
    try:
        fn()
        print(f"PASS  {name}")
    except Exception:
        fail += 1
        print(f"FAIL  {name}")
        traceback.print_exc()
print(f"\n{len(jobs) - fail}/{len(jobs)} passed")
sys.exit(1 if fail else 0)
