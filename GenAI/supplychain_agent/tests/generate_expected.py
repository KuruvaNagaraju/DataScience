"""Regenerates tests/test_questions.json. Expected values come from tests/manual_check.py (independent code)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import manual_check as mc  # noqa: E402

cases = []


def change(id_, q, sid, xs, mode, warn=(), note=""):
    cases.append({"id": id_, "kind": "what_if", "playbook": "fillrate_change", "question": q, "note": note,
                  "expected": {"supplier_id": sid, "mode": mode,
                               "scenarios": [{"x_signed": x, **{k: v for k, v in mc.fill_change(sid, x, mode).items()
                                                                if k in ("new_fill_pct", "gap_pp", "extra_shortfall_units", "exposure_value", "reliability_delta")}} for x in xs],
                               **{k: v for k, v in mc.fill_change(sid, xs[0], mode).items()
                                  if k in ("latest_fill_pct", "annual_ordered_qty", "avg_unit_cost")}},
                  "warnings_contain": list(warn)})


def thr(id_, q, sid, t, warn=(), note=""):
    r = mc.threshold(sid, t)
    cases.append({"id": id_, "kind": "what_if", "playbook": "fillrate_threshold", "question": q, "note": note,
                  "expected": {"supplier_id": sid, "threshold": t, **r}, "warnings_contain": list(warn)})


# ---- what-if Q1 -----------------------------------------------------------------------------------------
change("WI-01", "What if the fill rate of Falcon Component Works decreases by 5%?", 200073, [-5], "relative", note="baseline relative decrease")
change("WI-02", "What if the fill rate of Atlas Component Works increases by 3 percentage points?", 200657, [3], "pp", note="explicit pp mode")
change("WI-03", "What if the fill rate of Orion Materials Ltd drops by 10%?", 200000, [-10], "relative",
       warn=["No purchase orders"], note="supplier with ZERO POs in the trailing window -> exposure 0, flagged")
change("WI-04", "What if the fill rate of Sterling Fabrication Inc increases by 10%?", 200365, [10], "relative",
       warn=["capped"], note="single-SKU supplier; new fill rate would exceed 100%")
change("WI-05", "What if supplier 200584 fill rate falls by 4%?", 200584, [-4], "relative", warn=["Low sample"], note="id lookup; 1 PO in window")
change("WI-06", "What if the fill rate of Cascade Parts Group increases or decreases by 5%?", 200292, [5, -5], "relative", note="no direction -> both scenarios; single SKU")
change("WI-07", "What if Silverline Supply Co fill rate drops by 2.5 percentage points?", 200730, [-2.5], "pp", warn=["Low sample"], note="single SKU, 1 PO in window")
# ---- what-if Q2 -----------------------------------------------------------------------------------------
thr("WI-08", "What if the fill rate of Falcon Component Works falls below 90%?", 200073, 90.0, note="4 breaches; run-rate vs historical differ")
thr("WI-09", "What if the fill rate of Orion Materials Ltd falls below 60%?", 200000, 60.0, warn=["never been below"], note="threshold nobody has ever breached")
thr("WI-10", "What if the fill rate of Windsor Parts Group falls below 85% - how many times in the last 12 quarters?", 200876, 85.0,
    warn=["holds only 8"], note="asks for 12 quarters; data has 8 -> must flag, not invent")
thr("WI-11", "What if the fill rate of Sterling Fabrication Inc falls below 90%?", 200365, 90.0, warn=["already at or above"], note="latest above threshold -> no current gap")
thr("WI-12", "What if the fill rate of Meridian Supply Partners drops below 88%?", 200146, 88.0, note="mid-range threshold")

# ---- analytical ---------------------------------------------------------------------------------------
d = mc.dual_source()
cases.append({"id": "AN-01", "kind": "analytical", "playbook": "dual_source_cost",
              "question": "For SKUs that are dual-sourced, how much does unit_cost and moq vary between the primary and secondary supplier - is the primary supplier actually the cheaper option?",
              "note": "17 single-sourced SKUs must be excluded", "expected": d, "warnings_contain": []})
r = mc.risk_vs_reliability()
cases.append({"id": "AN-02", "kind": "analytical", "playbook": "risk_vs_reliability",
              "question": "Does risk tier in supplier master actually predict reliability score in supplier performance, or are some Low risk suppliers underperforming High risk ones?",
              "note": "", "expected": {"spearman_rho": r["spearman_rho"], "tier_means": r["tier_means"],
                                       "inverted_pairs": r["inverted_pairs"], "cross_tier_pairs": r["cross_tier_pairs"]}, "warnings_contain": ["Small sample"]})
l = mc.leadtime()
cases.append({"id": "AN-03", "kind": "analytical", "playbook": "leadtime_vs_delay",
              "question": "Is there a relationship between quoted_lead_time_days and delay_days - do suppliers who quote longer lead times delay less or more?",
              "note": "", "expected": l, "warnings_contain": ["delay_days differs"]})
# ---- robustness (no numeric expectation) --------------------------------------------------------------
for id_, q, status in [
    ("RB-01", "What is the weather in Paris today?", "unsupported"),
    ("RB-02", "What if the fill rate of Zzyzx Corp drops by 5%?", "needs_clarification"),
    ("RB-03", "What if the fill rate of <supplier> increases by 5%?", "needs_clarification"),
    ("RB-04", "What if the fill rate of Orion Materials Ltd changes?", "needs_clarification"),
    ("RB-05", "What if the fill rate of Falcon Component Works falls below 140%?", "needs_clarification"),
    ("RB-06", "What if the fill rate of Falcon Component Works falls to 70%?", "needs_clarification"),
]:
    cases.append({"id": id_, "kind": "robustness", "playbook": None, "question": q, "note": "", "expected": {}, "status": status, "warnings_contain": []})

Path(__file__).with_name("test_questions.json").write_text(json.dumps(cases, indent=2))
print(f"wrote {len(cases)} cases")

# ---- human-readable expected answers ---------------------------------------------------------------------
lines = ["# Test questions and expected answers", "",
         "Generated by `tests/generate_expected.py` from `tests/manual_check.py` (independent plain-Python/openpyxl calculator).",
         "Re-run everything with `python tests/run_tests.py` (or `pytest -q`).", ""]
for c in cases:
    lines += [f"## {c['id']} - {c['question']}", ""]
    if c["note"]:
        lines += [f"*Purpose:* {c['note']}", ""]
    if c["kind"] == "robustness":
        lines += [f"*Expected:* status `{c['status']}` (no number is returned; the agent asks or refuses)", ""]
        continue
    lines += [f"*Expected playbook:* `{c['playbook']}`", "", "*Expected values:*", ""]
    def flat(d, pre=""):
        for k, v in d.items():
            if isinstance(v, dict):
                yield from flat(v, f"{pre}{k}.")
            elif isinstance(v, list):
                for i, it in enumerate(v):
                    yield from flat(it, f"{pre}{k}[{i}].")
            else:
                yield f"{pre}{k}", v
    for k, v in flat(c["expected"]):
        lines.append(f"- `{k}` = {v:.4f}" if isinstance(v, float) else f"- `{k}` = {v}")
    if c["warnings_contain"]:
        lines += ["", "*Must flag:* " + "; ".join(f"“{w}”" for w in c["warnings_contain"])]
    lines.append("")
Path(__file__).with_name("EXPECTED_ANSWERS.md").write_text("\n".join(lines))
