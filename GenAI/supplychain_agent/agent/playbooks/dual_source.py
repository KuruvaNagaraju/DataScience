"""Analytical Q1: for dual-sourced SKUs, is the primary supplier actually cheaper? How do unit_cost and moq differ?"""
from __future__ import annotations

import pandas as pd

from ..datastore import DataStore
from .base import Playbook, Result, SlotOutcome, Step, register

REQ = {"sku_supplier_mapper": ["sku_id", "supplier_id", "is_primary", "unit_cost", "moq"],
       "supplier_master": ["supplier_id", "supplier_name"]}


def fill_slots(question: str, store: DataStore) -> SlotOutcome:
    return SlotOutcome({})


def run(slots: dict, store: DataStore) -> Result:
    mp = store.table("sku_supplier_mapper")
    sm = store.table("supplier_master")[["supplier_id", "supplier_name"]]
    res = Result("dual_source_cost", "Dual-sourced SKUs: primary vs secondary supplier", headline="", data_used=REQ)

    cnt = mp.groupby("sku_id").size()
    dual_skus = cnt[cnt == 2].index
    single = int((cnt == 1).sum())
    odd = cnt[cnt > 2]
    d = mp[mp.sku_id.isin(dual_skus)]

    rows, anomalies = [], []
    for sku, g in d.groupby("sku_id"):
        pri, sec = g[g.is_primary], g[~g.is_primary]
        if len(pri) != 1 or len(sec) != 1:
            anomalies.append(sku)
            continue
        p, s = pri.iloc[0], sec.iloc[0]
        rows.append({"sku_id": sku, "primary_supplier": int(p.supplier_id), "primary_cost": p.unit_cost,
                     "secondary_supplier": int(s.supplier_id), "secondary_cost": s.unit_cost,
                     "cost_diff_sec_minus_pri": s.unit_cost - p.unit_cost,
                     "secondary_premium_pct": (s.unit_cost / p.unit_cost - 1) * 100,
                     "primary_moq": int(p.moq), "secondary_moq": int(s.moq), "moq_diff_sec_minus_pri": int(s.moq - p.moq),
                     "primary_cheaper": bool(p.unit_cost < s.unit_cost)})
    t = pd.DataFrame(rows)
    n = len(t)
    if anomalies:
        res.warnings.append(f"SKUs with 2 mapper rows but not exactly 1 primary + 1 secondary were excluded: {anomalies}")
    if len(odd):
        res.warnings.append(f"SKUs with >2 suppliers are outside the 'dual-sourced' definition and were excluded: {list(odd.index)}")
    if n == 0:
        res.status = "needs_clarification"
        res.headline = "No dual-sourced SKUs found in sku_supplier_mapper."
        return res
    if n < 20:
        res.warnings.append(f"Small sample: only {n} dual-sourced SKUs, so averages are sensitive to individual SKUs.")

    cheaper = int(t.primary_cheaper.sum())
    equal = int((t.cost_diff_sec_minus_pri == 0).sum())
    pri_moq_lower = int((t.moq_diff_sec_minus_pri > 0).sum())
    pri_moq_higher = int((t.moq_diff_sec_minus_pri < 0).sum())
    stats = {
        "mean_premium_pct": t.secondary_premium_pct.mean(), "median_premium_pct": t.secondary_premium_pct.median(),
        "min_premium_pct": t.secondary_premium_pct.min(), "max_premium_pct": t.secondary_premium_pct.max(),
        "mean_cost_diff": t.cost_diff_sec_minus_pri.mean(), "mean_moq_diff": t.moq_diff_sec_minus_pri.mean(),
    }
    res.assumptions += [
        "Dual-sourced = a sku_id with exactly 2 rows in sku_supplier_mapper (one is_primary=True, one False).",
        "'Cheaper' compares unit_cost only (no freight, taxes, volume tiers, or currency; none exist in the data).",
        "Secondary premium % = (secondary_cost / primary_cost - 1) x 100, so positive = primary is cheaper.",
        f"{single} single-sourced SKU(s) have no secondary supplier and are not part of this comparison.",
    ]
    res.steps += [
        Step("Identify dual-sourced SKUs", "sku_id with COUNT(supplier_id) = 2 in sku_supplier_mapper",
             f"{len(cnt)} SKUs total, {single} single-sourced", f"{n} dual-sourced SKUs"),
        Step("Pair primary with secondary", "join on sku_id; split by is_primary", f"{n} pairs", f"{n} rows (table below)"),
        Step("Cost comparison", "primary_cheaper = primary unit_cost < secondary unit_cost",
             f"{cheaper} cheaper, {equal} equal, {n - cheaper - equal} dearer", f"primary cheaper in {cheaper}/{n}"),
        Step("Premium statistics", "secondary_premium_pct = (sec/pri - 1) x 100",
             f"mean {stats['mean_premium_pct']:.1f}%, median {stats['median_premium_pct']:.1f}%",
             f"range {stats['min_premium_pct']:.1f}% to {stats['max_premium_pct']:.1f}%"),
        Step("MOQ comparison", "moq_diff = secondary_moq - primary_moq",
             f"secondary MOQ higher in {pri_moq_lower}, lower in {pri_moq_higher}", f"mean diff {stats['mean_moq_diff']:+,.0f} units"),
    ]
    out = t.copy()
    for c in ("cost_diff_sec_minus_pri", "secondary_premium_pct"):
        out[c] = out[c].round(2)
    res.tables.append(("Per-SKU comparison", out.drop(columns="primary_cheaper")))
    if cheaper < n:
        dearer = t[~t.primary_cheaper]
        res.tables.append(("SKUs where the primary is NOT the cheaper option", dearer[["sku_id", "primary_cost", "secondary_cost", "primary_supplier", "secondary_supplier"]]))
    verdict = ("Yes - the primary supplier is cheaper on every dual-sourced SKU" if cheaper == n
               else f"Mostly - the primary is cheaper on {cheaper} of {n} dual-sourced SKUs")
    res.headline = (f"{verdict}. The secondary supplier costs {stats['mean_premium_pct']:.1f}% more on average "
                    f"(median {stats['median_premium_pct']:.1f}%, range {stats['min_premium_pct']:.1f}%-{stats['max_premium_pct']:.1f}%). "
                    f"The secondary's MOQ is {'higher' if stats['mean_moq_diff'] > 0 else 'lower'} on average by {abs(stats['mean_moq_diff']):,.0f} units "
                    f"(higher in {pri_moq_lower} of {n} SKUs).")
    res.payload = {"n_dual": n, "primary_cheaper": cheaper, "equal": equal, "single_sourced": single, **stats,
                   "moq_secondary_higher": pri_moq_lower}
    return res


register(Playbook(
    id="dual_source_cost", kind="analytical", title="Dual-sourced SKUs: primary vs secondary cost and MOQ",
    description="For SKUs that are dual-sourced with two suppliers, how much does unit cost and moq vary between the primary "
                "and secondary supplier; is the primary supplier actually the cheaper option",
    examples=["For dual-sourced SKUs how much does unit_cost and moq vary between primary and secondary supplier?",
              "Is the primary supplier cheaper than the secondary?"],
    keywords=["dual", "sourced", "primary", "secondary", "unit", "cost", "moq", "cheaper", "sku", "supplier"],
    requires=REQ, fill_slots=fill_slots, run=run))
