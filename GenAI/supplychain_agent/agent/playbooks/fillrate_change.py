"""What-if Q1: 'What if the fill rate of <supplier> increases or decreases by X%?'  (7 formula steps)."""
from __future__ import annotations

import re

import pandas as pd

from ..datastore import DataStore
from ..slots import extract_change, extract_threshold, resolve_supplier
from ._common import REQUIRES_FILL, build_fill_context
from .base import Playbook, Result, SlotOutcome, Step, register


def _new_fill(latest: float, x_signed: float, mode: str) -> float:
    return latest * (1 + x_signed / 100) if mode == "relative" else latest + x_signed


def _scenario(ctx, x_signed: float, mode: str, avg_cost: float | None = None) -> dict:
    cost = ctx.avg_unit_cost if avg_cost is None else avg_cost
    raw_new = _new_fill(ctx.latest_fill_pct, x_signed, mode)
    new = min(100.0, max(0.0, raw_new))
    gap = ctx.latest_fill_pct - new                      # Step 2 (positive = fill rate got worse)
    extra = ctx.annual_ordered_qty * gap / 100 + 0.0     # Step 4 (+0.0 normalises -0.0)
    return {"mode": mode, "x_signed": x_signed, "raw_new_fill_pct": raw_new, "new_fill_pct": new,
            "capped": raw_new != new, "gap_pp": gap, "extra_shortfall_units": extra,
            "avg_unit_cost": cost, "exposure_value": extra * cost + 0.0, "reliability_delta": gap / 2}


def fill_slots(question: str, store: DataStore) -> SlotOutcome:
    ch = extract_change(question)
    sup = resolve_supplier(question, store)
    q = question.lower()
    # a threshold-style phrasing ("below 85%") belongs to the other playbook unless an explicit "by X" change is given
    if extract_threshold(question)["threshold"] is not None and not re.search(r"\bby\s*[+-]?\d", q):
        return SlotOutcome({}, ["change (this reads as a threshold question)"], [])
    if re.search(r"\bto\s+\d+(\.\d+)?\s*(%|percent)", q) and not re.search(r"\bby\s*[+-]?\d", q):
        return SlotOutcome({}, ["change (a target level 'to X%' is not a relative or pp change; say 'by X%')"], [])
    slots = {"supplier_id": sup.supplier_id, "supplier_name": sup.supplier_name,
             "x": ch["x"], "direction": ch["direction"], "mode": ch["mode"], "mode_explicit": ch["mode_explicit"]}
    missing, notes = [], []
    if sup.supplier_id is None:
        missing.append("supplier")
        notes.append(f"{sup.note}; known suppliers include: {', '.join(sup.candidates[:5])}")
    elif sup.note:
        notes.append(f"Supplier resolved as {sup.supplier_name} ({sup.note}).")
    if ch["x"] is None:
        missing.append("X (the % change)")
    return SlotOutcome(slots, missing, notes)


def run(slots: dict, store: DataStore) -> Result:
    ctx = build_fill_context(int(slots["supplier_id"]), store)
    x, mode = float(slots["x"]), slots["mode"]
    other = "pp" if mode == "relative" else "relative"
    directions = {"up": [x], "down": [-x], "both": [x, -x]}[slots["direction"]]
    scen = [_scenario(ctx, xs, mode) for xs in directions]

    res = Result("fillrate_change", f"Fill-rate what-if: {ctx.supplier_name} ({ctx.supplier_id})", headline="")
    res.data_used = {k: v for k, v in REQUIRES_FILL.items()}
    res.warnings += ctx.warnings

    # ---- assumptions (explicit ambiguity resolution) --------------------------------------------
    why = "stated in the question" if slots.get("mode_explicit") else "default because the question said '%' without 'percentage points'"
    res.assumptions += [
        f"X interpreted as a **{'relative % change' if mode == 'relative' else 'percentage-point change'}** ({why}); "
        f"the {other} reading is shown in the sensitivity table.",
        f"'Trailing 12 months' is anchored to MAX(po_date) in po_details = {ctx.anchor_date.date()} (not today's date); "
        f"window = {ctx.window_start.date()} to {ctx.anchor_date.date()}, lower bound inclusive.",
        f"avg_unit_cost is **{ctx.cost_basis}**, using the supplier's own (sku_id, supplier_id) price rows; "
        "flat-average and all-history-weighted alternatives are in the sensitivity table.",
        f"'Latest' fill rate = most recent quarter in supplier_performance ({ctx.latest_period}).",
    ]
    if slots["direction"] == "both":
        res.assumptions.append("Direction not specified, so both +X and -X are evaluated.")

    # ---- steps (shown for each scenario; shared steps shown once) --------------------------------
    res.steps.append(Step("Latest fill rate", "latest_fill_pct = fill_rate_pct at MAX(period)",
                          f"supplier {ctx.supplier_id}, period {ctx.latest_period}", f"{ctx.latest_fill_pct:.2f}%"))
    res.steps.append(Step("Yearly order volume (Step 3)",
                          "annual_ordered_qty = SUM(ordered_qty) WHERE po_date >= MAX(po_date) - 12 months",
                          f"{ctx.n_pos_window} PO(s) from {ctx.window_start.date()}", f"{ctx.annual_ordered_qty:,} units"))
    ct = ctx.cost_table
    terms = " + ".join(f"{r.share_12m:.3f}x{r.unit_cost:.2f}" for r in ct.itertuples() if r.ordered_qty_12m > 0)
    res.steps.append(Step("Weighted avg unit cost (Step 5)", "avg_unit_cost = SUM(share_of_qty x unit_cost)",
                          terms or "n/a", f"${ctx.avg_unit_cost:,.4f}"))
    for s in scen:
        tag = f"[{'+' if s['x_signed'] > 0 else '-'}{abs(s['x_signed']):g}{'%' if mode == 'relative' else ' pp'}] "
        f = ("latest_fill_pct x (1 + X/100)" if mode == "relative" else "latest_fill_pct + X")
        res.steps += [
            Step(tag + "New fill rate (Step 1)", f"new_fill_pct = {f}",
                 f"{ctx.latest_fill_pct:.2f} with X={s['x_signed']:+g}", f"{s['new_fill_pct']:.4f}%"),
            Step(tag + "Gap (Step 2)", "gap_pp = latest_fill_pct - new_fill_pct",
                 f"{ctx.latest_fill_pct:.2f} - {s['new_fill_pct']:.4f}", f"{s['gap_pp']:+.4f} pp"),
            Step(tag + "Extra shortfall (Step 4)", "extra_shortfall_units = annual_ordered_qty x gap_pp/100",
                 f"{ctx.annual_ordered_qty:,} x {s['gap_pp']:+.4f}/100", f"{s['extra_shortfall_units']:+,.2f} units"),
            Step(tag + "Dollar exposure (Step 6)", "exposure_value = extra_shortfall_units x avg_unit_cost",
                 f"{s['extra_shortfall_units']:+,.2f} x {ctx.avg_unit_cost:,.4f}", f"${s['exposure_value']:+,.2f}"),
            Step(tag + "Reliability impact (Step 7)", "reliability_delta = gap_pp / 2 (score drops by this much)",
                 f"{s['gap_pp']:+.4f} / 2", f"{-s['reliability_delta']:+.4f} points"),
        ]
        if s["capped"]:
            res.warnings.append(f"Uncapped new fill rate would be {s['raw_new_fill_pct']:.2f}% (outside 0-100); "
                                f"capped at {s['new_fill_pct']:.0f}% before computing the gap.")

    # ---- sensitivity ---------------------------------------------------------------------------------------
    rows = []
    for xs in directions:
        for m in (mode, other):
            for label, cost in [("primary (12m-weighted)", ctx.avg_unit_cost)] + \
                    [(k, v) for k, v in ctx.alt_costs.items() if v is not None]:
                sc = _scenario(ctx, xs, m, cost)
                rows.append({"change": f"{xs:+g}", "X as": m, "unit-cost basis": label,
                             "new_fill_%": round(sc["new_fill_pct"], 3), "gap_pp": round(sc["gap_pp"], 3),
                             "extra_units": round(sc["extra_shortfall_units"], 2),
                             "exposure_$": round(sc["exposure_value"], 2)})
    res.tables.append(("Sensitivity to the ambiguous choices", pd.DataFrame(rows)))
    res.tables.append(("avg_unit_cost inputs (this supplier's SKUs)",
                       ctx.cost_table[["sku_id", "unit_cost", "ordered_qty_12m", "share_12m"]].round(4)))

    if ctx.reliability_resid_max_global > 0.01:
        res.warnings.append(
            f"reliability_score is only approximately (otif+fill)/2 in the data (max deviation "
            f"{ctx.reliability_resid_max_global:.2f} points across all rows), so reliability_delta = gap_pp/2 is an estimate.")

    # ---- headline --------------------------------------------------------------------------------------------------
    parts = []
    for s in scen:
        verb = "more" if s["extra_shortfall_units"] >= 0 else "fewer"
        parts.append(f"{s['x_signed']:+g}{'%' if mode == 'relative' else ' pp'}: fill {ctx.latest_fill_pct:.2f}% -> "
                     f"{s['new_fill_pct']:.2f}%, {abs(s['extra_shortfall_units']):,.1f} {verb} units short per year, "
                     f"exposure ${s['exposure_value']:+,.2f}, reliability {-s['reliability_delta']:+.2f} pts")
    res.headline = " | ".join(parts)
    res.payload = {"supplier_id": ctx.supplier_id, "latest_fill_pct": ctx.latest_fill_pct,
                   "annual_ordered_qty": ctx.annual_ordered_qty, "avg_unit_cost": ctx.avg_unit_cost,
                   "n_pos_window": ctx.n_pos_window, "scenarios": scen, "mode": mode}
    return res


register(Playbook(
    id="fillrate_change", kind="what_if", title="Fill rate what-if: change by X%",
    description="What if the fill rate of a supplier increases decreases changes improves drops by X percent or "
                "percentage points; impact on shortfall units, dollar exposure and reliability score",
    examples=["What if the fill rate of Orion Materials increases by 5%?",
              "What if supplier 200073 fill rate drops by 10 percentage points?",
              "Fill rate of Atlas falls 3% - what is the exposure?"],
    keywords=["fill", "rate", "what-if", "increase", "decrease", "change", "exposure", "shortfall", "reliability"],
    requires=REQUIRES_FILL, fill_slots=fill_slots, run=run))
