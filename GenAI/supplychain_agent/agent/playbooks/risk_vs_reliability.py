"""Analytical Q2: does risk_tier predict reliability_score, or do some 'Low' suppliers underperform 'High' ones?"""
from __future__ import annotations

import pandas as pd
from scipy import stats

from ..datastore import DataStore, period_key
from .base import Playbook, Result, SlotOutcome, Step, register

REQ = {"supplier_master": ["supplier_id", "supplier_name", "risk_tier"],
       "supplier_performance": ["supplier_id", "period", "reliability_score"]}
ORDER = {"Low": 1, "Medium": 2, "High": 3}


def fill_slots(question: str, store: DataStore) -> SlotOutcome:
    return SlotOutcome({})


def run(slots: dict, store: DataStore) -> Result:
    sm = store.table("supplier_master")[["supplier_id", "supplier_name", "risk_tier"]]
    sp = store.table("supplier_performance")
    res = Result("risk_vs_reliability", "Does risk_tier predict reliability_score?", headline="", data_used=REQ)

    unknown = sorted(set(sm.risk_tier) - set(ORDER))
    if unknown:
        res.warnings.append(f"Unrecognised risk_tier values {unknown} were excluded from the rank correlation.")
    df = sp.merge(sm, on="supplier_id", how="inner")
    df = df[df.risk_tier.isin(ORDER)]
    sup = (df.groupby(["supplier_id", "supplier_name", "risk_tier"]).reliability_score
             .agg(mean_reliability="mean", n_quarters="count").reset_index())
    sup["tier_rank"] = sup.risk_tier.map(ORDER)
    latest_p = max(df.period, key=period_key)
    sup = sup.merge(df[df.period == latest_p][["supplier_id", "reliability_score"]]
                    .rename(columns={"reliability_score": "latest_reliability"}), on="supplier_id", how="left")

    tier = (sup.groupby("risk_tier").agg(suppliers=("supplier_id", "count"), mean=("mean_reliability", "mean"),
                                         median=("mean_reliability", "median"), min=("mean_reliability", "min"),
                                         max=("mean_reliability", "max")).reindex(list(ORDER)).reset_index())

    rho, p = stats.spearmanr(sup.tier_rank, sup.mean_reliability)
    groups = [g.mean_reliability.values for _, g in sup.groupby("risk_tier") if len(g) > 0]
    kw_p = stats.kruskal(*groups).pvalue if len(groups) >= 2 and all(len(g) >= 1 for g in groups) else float("nan")
    rho_rows, p_rows = stats.spearmanr(df.risk_tier.map(ORDER), df.reliability_score)

    # inversions: low-risk supplier whose mean reliability is below a higher-risk supplier's
    pairs = []
    for lo in ("Low", "Medium"):
        for hi in [t for t in ORDER if ORDER[t] > ORDER[lo]]:
            for a in sup[sup.risk_tier == lo].itertuples():
                for b in sup[sup.risk_tier == hi].itertuples():
                    if a.mean_reliability < b.mean_reliability:
                        pairs.append({"lower_risk_supplier": f"{a.supplier_name} ({lo})", "mean_rel": round(a.mean_reliability, 2),
                                      "outperformed_by": f"{b.supplier_name} ({hi})", "their_mean_rel": round(b.mean_reliability, 2),
                                      "gap": round(b.mean_reliability - a.mean_reliability, 2)})
    inv = pd.DataFrame(pairs).sort_values("gap", ascending=False) if pairs else pd.DataFrame()
    total_pairs = sum(len(sup[sup.risk_tier == lo]) * len(sup[sup.risk_tier == hi])
                      for lo in ORDER for hi in ORDER if ORDER[lo] < ORDER[hi])
    low_under = sorted({r["lower_risk_supplier"] for r in pairs if r["lower_risk_supplier"].endswith("(Low)")})
    low_under_high = sorted({r["lower_risk_supplier"] for r in pairs if r["lower_risk_supplier"].endswith("(Low)")
                             and r["outperformed_by"].endswith("(High)")})

    res.assumptions += [
        "Supplier-level unit of analysis: each supplier's reliability_score averaged over all its quarters "
        f"({sup.n_quarters.min()}-{sup.n_quarters.max()} per supplier), so quarters are not double-counted as independent suppliers.",
        "risk_tier is ordered Low < Medium < High; a predictive tier should show a NEGATIVE rank correlation with reliability.",
        "Spearman rank correlation used (tiers are ordinal, n is small); Kruskal-Wallis tests whether the tier groups differ at all.",
        f"A row-level Spearman over all {len(df)} supplier-quarters is reported for reference only (rows from the same supplier are not independent).",
    ]
    res.steps += [
        Step("Join", "supplier_performance JOIN supplier_master ON supplier_id", f"{len(df)} supplier-quarters, {len(sup)} suppliers", "joined"),
        Step("Aggregate per supplier", "mean_reliability = AVG(reliability_score) per supplier", f"{len(sup)} suppliers", "see table"),
        Step("Group by tier", "mean of supplier means per risk_tier", ", ".join(f"{r.risk_tier}: {r.mean:.2f} (n={r.suppliers})" for r in tier.itertuples()), "see table"),
        Step("Rank correlation", "Spearman(tier_rank, mean_reliability)", f"n={len(sup)} suppliers", f"rho = {rho:+.3f}, p = {p:.3f}"),
        Step("Group-difference test", "Kruskal-Wallis across tiers", f"{len(groups)} groups", f"p = {kw_p:.3f}"),
        Step("Inversions", "count (lower-risk, higher-risk) supplier pairs where lower-risk mean < higher-risk mean",
             f"{total_pairs} cross-tier pairs", f"{len(pairs)} inverted pair(s)"),
    ]
    res.tables += [("Mean reliability by risk tier", tier.round(2)),
                   ("Suppliers ranked by mean reliability", sup.sort_values("mean_reliability", ascending=False)
                    [["supplier_id", "supplier_name", "risk_tier", "mean_reliability", "latest_reliability"]].round(2))]
    if len(inv):
        res.tables.append(("Inverted pairs (lower-risk supplier worse than higher-risk supplier)", inv.head(15)))

    smallest = int(sup.groupby("risk_tier").size().min())
    res.warnings.append(f"Small sample: {len(sup)} suppliers (smallest tier has {smallest}); statistical power is low, treat p-values as indicative.")
    means = [r.mean for r in tier.itertuples()]
    monotonic = all(a >= b for a, b in zip(means, means[1:]))
    if p < 0.05 and rho <= -0.5:
        verdict = "Yes - risk_tier is a meaningful (statistically significant) predictor of reliability"
    elif rho <= -0.3 and p < 0.1:
        verdict = "Weakly - risk_tier points the right way but the evidence is marginal"
    elif abs(rho) < 0.2:
        verdict = ("No - there is no monotonic relationship between risk_tier and reliability"
                   + ("" if monotonic else "; tier means are not even ordered Low > Medium > High"))
        if kw_p < 0.1:
            verdict += " (the tiers do differ, but not in the order the labels imply)"
    elif rho < 0:
        verdict = "Not reliably - the direction is right but the signal is not distinguishable from noise"
    else:
        verdict = "No - higher risk tiers do not have lower reliability in this data (correlation has the wrong sign)"
    res.headline = (f"{verdict} (Spearman rho = {rho:+.2f}, p = {p:.3f}; Kruskal-Wallis p = {kw_p:.3f}). "
                    f"Tier means: " + ", ".join(f"{r.risk_tier} {r.mean:.1f}" for r in tier.itertuples()) +
                    f". {len(pairs)} of {total_pairs} cross-tier supplier pairs are inverted"
                    + (f"; Low-risk suppliers that trail at least one higher-risk supplier: {', '.join(s.replace(' (Low)', '') for s in low_under)}." if low_under else "."))
    res.payload = {"spearman_rho": float(rho), "spearman_p": float(p), "kruskal_p": float(kw_p),
                   "row_level_rho": float(rho_rows), "tier_means": {r.risk_tier: float(r.mean) for r in tier.itertuples()},
                   "inverted_pairs": len(pairs), "cross_tier_pairs": total_pairs,
                   "low_risk_underperformers": [s.replace(" (Low)", "") for s in low_under],
                   "low_trailing_high": [s.replace(" (Low)", "") for s in low_under_high]}
    return res


register(Playbook(
    id="risk_vs_reliability", kind="analytical", title="Risk tier vs reliability score",
    description="Does risk tier in supplier master predict reliability score in supplier performance; are some Low risk "
                "suppliers underperforming High risk ones; correlation between risk_tier and reliability",
    examples=["Does risk tier in supplier master actually predict reliability score in supplier performance?",
              "Are Low risk suppliers underperforming High risk suppliers?"],
    keywords=["risk", "tier", "reliability", "score", "predict", "low", "high", "underperforming", "supplier", "master"],
    requires=REQ, fill_slots=fill_slots, run=run))
