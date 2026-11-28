"""What-if Q2: 'What if the fill rate of <supplier> falls below X%?'  (gap, breach count, run-rate vs historical)."""
from __future__ import annotations

import pandas as pd

from ..datastore import DataStore, period_key, quarter_label
from ..slots import extract_change, extract_threshold, resolve_supplier
from ._common import REQUIRES_FILL, build_fill_context
from .base import Playbook, Result, SlotOutcome, Step, register


def fill_slots(question: str, store: DataStore) -> SlotOutcome:
    th = extract_threshold(question)
    sup = resolve_supplier(question, store)
    slots = {"supplier_id": sup.supplier_id, "supplier_name": sup.supplier_name, **th}
    missing, notes = [], []
    if sup.supplier_id is None:
        missing.append("supplier")
        notes.append(f"{sup.note}; known suppliers include: {', '.join(sup.candidates[:5])}")
    elif sup.note:
        notes.append(f"Supplier resolved as {sup.supplier_name} ({sup.note}).")
    if th["threshold"] is None:
        missing.append("threshold (the minimum acceptable fill rate, e.g. 'below 85%')")
    return SlotOutcome(slots, missing, notes)


def run(slots: dict, store: DataStore) -> Result:
    ctx = build_fill_context(int(slots["supplier_id"]), store)
    thr = float(slots["threshold"])
    sp = store.table("supplier_performance")
    po = store.table("po_details")
    res = Result("fillrate_threshold", f"Fill-rate threshold what-if: {ctx.supplier_name} ({ctx.supplier_id})", headline="")
    res.data_used = dict(REQUIRES_FILL)
    res.warnings += ctx.warnings

    if thr < 0 or thr > 100:
        res.status = "needs_clarification"
        res.headline = f"Threshold {thr:g} is outside the 0-100 range of fill_rate_pct; please restate it as a percentage."
        return res
    if thr <= 1 and not slots.get("has_percent_sign"):
        res.warnings.append(f"Threshold {thr:g} looks like a fraction; it was used as {thr:g}% (fill_rate_pct is on a 0-100 scale). "
                            f"Ask again with e.g. '{thr * 100:g}%' if you meant that.")

    # ---- periods in scope --------------------------------------------------------------------------------------
    s = sp[sp.supplier_id == ctx.supplier_id].copy()
    s["_k"] = s.period.map(period_key)
    s = s.sort_values("_k").drop(columns="_k")
    n_avail = len(s)
    lb = slots.get("lookback_quarters")
    if lb is not None and lb > n_avail:
        res.warnings.append(f"The question asks about the last {lb} quarters but supplier_performance holds only {n_avail} "
                            f"({s.period.iloc[0]} to {s.period.iloc[-1]}). Counts below use all {n_avail}; "
                            f"anything older is not in the data and was not guessed.")
    elif lb is not None:
        s = s.tail(lb)
    in_scope = len(s)

    res.assumptions += [
        "'Below' is strict: a quarter breaches when fill_rate_pct < threshold (equal is not a breach).",
        f"'Latest' fill rate = most recent quarter ({ctx.latest_period}). Period labels are treated as calendar quarters "
        "(verified: lead_time_performance.period always matches the calendar quarter of order_date).",
        f"'Trailing 12 months' anchored to MAX(po_date) = {ctx.anchor_date.date()} (window {ctx.window_start.date()} to {ctx.anchor_date.date()}).",
        f"avg_unit_cost is {ctx.cost_basis}; the same single value prices both the run-rate and the historical exposure, as the formula specifies.",
        "Run-rate (forward-looking) and historical (already incurred) exposures answer different questions and are reported separately, never summed.",
    ]

    # ---- Step 1: gap today -------------------------------------------------------------------------------------------
    gap_raw = thr - ctx.latest_fill_pct
    gap_eff = max(gap_raw, 0.0)
    res.steps.append(Step("Latest fill rate", "latest_fill_pct = fill_rate_pct at MAX(period)",
                          f"{ctx.latest_period}", f"{ctx.latest_fill_pct:.2f}%"))
    res.steps.append(Step("Gap today (Step 1)", "gap_pp = threshold_pct - latest_fill_pct",
                          f"{thr:g} - {ctx.latest_fill_pct:.2f}", f"{gap_raw:+.2f} pp"))
    if gap_raw <= 0:
        res.warnings.append(f"Latest fill rate ({ctx.latest_fill_pct:.2f}%) is already at or above the {thr:g}% threshold, so there is "
                            f"no current shortfall; the run-rate exposure is 0 (the raw gap is shown as negative, not clamped in the step).")

    # ---- Step 2: breach count ---------------------------------------------------------------------------------------
    s["breached"] = s.fill_rate_pct < thr
    breach_count = int(s.breached.sum())
    res.steps.append(Step("Breach count (Step 2)", "breach_count = COUNT(period) WHERE fill_rate_pct < threshold_pct",
                          f"{in_scope} quarter(s) examined", f"{breach_count} of {in_scope}"))

    # ---- Step 3a: run-rate ----------------------------------------------------------------------------------------------
    runrate = ctx.annual_ordered_qty * gap_eff / 100 * ctx.avg_unit_cost
    res.steps.append(Step("Run-rate exposure (Step 3a)", "gap_value_runrate = annual_ordered_qty x gap_pp/100 x avg_unit_cost",
                          f"{ctx.annual_ordered_qty:,} x {gap_eff:.2f}/100 x {ctx.avg_unit_cost:,.4f}", f"${runrate:,.2f} per year"))

    # ---- Step 3b: historical -------------------------------------------------------------------------------------------
    po_q = po[po.supplier_id == ctx.supplier_id].copy()
    po_q["period"] = po_q.po_date.map(quarter_label)
    qty_by_q = po_q.groupby("period").ordered_qty.sum()
    npo_by_q = po_q.groupby("period").size()
    b = s[s.breached].copy()
    b["ordered_qty_q"] = b.period.map(qty_by_q).fillna(0).astype(int)
    b["n_pos_q"] = b.period.map(npo_by_q).fillna(0).astype(int)
    b["gap_pp_q"] = thr - b.fill_rate_pct
    b["exposure_$"] = b.ordered_qty_q * b.gap_pp_q / 100 * ctx.avg_unit_cost
    hist = float(b["exposure_$"].sum())
    empty_q = b[b.n_pos_q == 0].period.tolist()
    if empty_q:
        res.warnings.append(f"Breached quarter(s) {empty_q} have no POs in po_details, so they contribute $0 to the historical total; "
                            f"the true historical cost for those quarters is unknown, not zero.")
    if breach_count and (b.n_pos_q > 0).sum() < breach_count:
        res.warnings.append(f"breach_count = {breach_count} but only {(b.n_pos_q > 0).sum()} breached quarter(s) have PO data to price.")
    res.steps.append(Step("Historical exposure (Step 3b)",
                          "gap_value_historical = SUM over breached quarters of ordered_qty_q x gap_pp_q/100 x avg_unit_cost",
                          f"{breach_count} breached quarter(s); see table", f"${hist:,.2f} (already incurred)"))

    if breach_count:
        tbl = b[["period", "fill_rate_pct", "gap_pp_q", "n_pos_q", "ordered_qty_q", "exposure_$"]].copy()
        tbl[["gap_pp_q", "exposure_$"]] = tbl[["gap_pp_q", "exposure_$"]].round(2)
        res.tables.append(("Breached quarters (historical exposure, Step 3b)", tbl))
    res.tables.append(("Fill rate by quarter", s[["period", "fill_rate_pct", "breached"]]))
    if ctx.n_pos_window == 0 or breach_count == 0:
        pass
    else:
        res.tables.append(("avg_unit_cost inputs", ctx.cost_table[["sku_id", "unit_cost", "ordered_qty_12m", "share_12m"]].round(4)))

    if breach_count == 0:
        res.warnings.append(f"The supplier has never been below {thr:g}% in the {in_scope} quarter(s) examined, so historical exposure is $0.")
    res.headline = (f"Latest fill {ctx.latest_fill_pct:.2f}% vs threshold {thr:g}%: gap {gap_raw:+.2f} pp. "
                    f"Breached in {breach_count} of {in_scope} quarters. "
                    f"Forward run-rate exposure ${runrate:,.2f}/yr; historical (already incurred) ${hist:,.2f}.")
    res.payload = {"supplier_id": ctx.supplier_id, "latest_fill_pct": ctx.latest_fill_pct, "threshold": thr,
                   "gap_pp": gap_raw, "breach_count": breach_count, "quarters_examined": in_scope,
                   "annual_ordered_qty": ctx.annual_ordered_qty, "avg_unit_cost": ctx.avg_unit_cost,
                   "gap_value_runrate": runrate, "gap_value_historical": hist}
    return res


register(Playbook(
    id="fillrate_threshold", kind="what_if", title="Fill rate what-if: falls below threshold",
    description="What if the fill rate of a supplier falls below a threshold minimum acceptable percent; gap breach count "
                "how many quarters breached run-rate exposure and historical exposure",
    examples=["What if the fill rate of Orion Materials falls below 85%?",
              "How many quarters has supplier 200292 been under an 80% fill rate threshold and what did it cost?",
              "Fill rate threshold of 90% for Falcon Component Works - breaches?"],
    keywords=["fill", "rate", "threshold", "below", "under", "breach", "gap", "minimum", "exposure", "historical", "run-rate"],
    requires=REQUIRES_FILL, fill_slots=fill_slots, run=run))
