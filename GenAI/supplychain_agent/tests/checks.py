"""Dependency-free test logic shared by pytest (test_agent.py) and the stdlib runner (run_tests.py)."""
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))

from agent.harness import Harness  # noqa: E402
from agent.llm import plan  # noqa: E402

CASES = json.loads((Path(__file__).parent / "test_questions.json").read_text())
H = Harness(use_llm=False)


def close(a, b, tol=1e-6):
    return math.isclose(a, b, rel_tol=tol, abs_tol=1e-6)


def check(actual, expected, path=""):
    if isinstance(expected, dict):
        for k, v in expected.items():
            assert k in actual, f"missing {path}{k}"
            check(actual[k], v, f"{path}{k}.")
    elif isinstance(expected, list):
        assert len(actual) == len(expected), f"{path} length"
        for i, (a, e) in enumerate(zip(actual, expected)):
            check(a, e, f"{path}{i}.")
    elif isinstance(expected, (int, float)) and not isinstance(expected, bool):
        assert close(float(actual), float(expected)), f"{path}: agent={actual} expected={expected}"
    else:
        assert actual == expected, f"{path}: {actual} != {expected}"


def run_case(case):
    ans = H.ask(case["question"])
    res = ans.result
    if case["kind"] == "robustness":
        assert res.status == case["status"], res.headline
        return
    assert res.status == "ok", res.headline
    assert res.playbook_id == case["playbook"]
    payload = dict(res.payload)
    if "spearman_rho" in payload and "rel_spearman_rho" in payload:   # lead-time: compare the order-level value
        pass
    check(payload, case["expected"])
    text = " ".join(res.warnings)
    for frag in case["warnings_contain"]:
        assert frag in text, f"expected warning containing {frag!r}; got {res.warnings}"
    assert res.steps and res.assumptions, "answer must show steps and assumptions"


def interpretation_is_stated():
    r = H.ask("What if the fill rate of Falcon Component Works decreases by 5%?").result
    assert any("relative % change" in a for a in r.assumptions)
    assert any("MAX(po_date)" in a for a in r.assumptions)
    assert any("weighted" in a for a in r.assumptions)


def pp_vs_relative_differ():
    rel = H.ask("What if Falcon Component Works fill rate drops by 5%?").result.payload["scenarios"][0]
    pp = H.ask("What if Falcon Component Works fill rate drops by 5 percentage points?").result.payload["scenarios"][0]
    assert rel["gap_pp"] != pp["gap_pp"] and close(pp["gap_pp"], 5.0)


def runrate_and_historical_not_mixed():
    p = H.ask("What if the fill rate of Falcon Component Works falls below 90%?").result.payload
    assert p["gap_value_runrate"] != p["gap_value_historical"]


def deterministic():
    q = "What if the fill rate of Atlas Component Works falls below 85%?"
    a, b = Harness(use_llm=False).ask(q).result.payload, Harness(use_llm=False).ask(q).result.payload
    assert a == b


def schema_drift_is_refused(tmp_path):
    import pandas as pd
    src = ROOT / "data" / "supply_chain_mock_data.xlsx"
    sheets = pd.read_excel(src, sheet_name=None)
    sheets["supplier_performance"] = sheets["supplier_performance"].drop(columns=["fill_rate_pct"])
    bad = tmp_path / "bad.xlsx"
    with pd.ExcelWriter(bad) as w:
        for k, v in sheets.items():
            v.to_excel(w, sheet_name=k, index=False)
    ans = Harness(bad, use_llm=False).ask("What if the fill rate of Falcon Component Works decreases by 5%?")
    assert ans.result.status == "unsupported" and "fill_rate_pct" in ans.result.headline


def llm_planner_is_validated_and_optional():
    class Msg:
        def __init__(self, t): self.content = [type("B", (), {"type": "text", "text": t})()]
    class Fake:
        def __init__(self, t): self.messages = type("M", (), {"create": lambda s, **k: Msg(t)})()
    pbs = list(H.router.pbs)
    ok = plan("q", pbs, Fake('{"playbook_id": "fillrate_change", "slots": {}}'))
    assert ok and ok["playbook_id"] == "fillrate_change"
    assert plan("q", pbs, Fake('{"playbook_id": "made_up"}')) is None      # hallucinated id rejected
    assert plan("q", pbs, Fake("not json")) is None                         # garbage -> fall back to rules
