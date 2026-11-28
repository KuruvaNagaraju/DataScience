"""Analytical Q3: relationship between quoted_lead_time_days and delay_days (padding vs chronic overpromising)."""
from __future__ import annotations

import pandas as pd
from scipy import stats

from ..datastore import DataStore
from .base import Playbook, Result, SlotOutcome, Step, register

REQ = {"lead_time_performance": ["supplier_id", "sku_id", "quoted_lead_time_days", "actual_lead_time_days", "delay_days"],
       "supplier_master": ["supplier_id", "supplier_name"]}


def fill_slots(question: str, store: DataStore) -> SlotOutcome:
    return SlotOutcome({})


def _corr(x, y):
    if len(x) < 3 or x.nunique() < 2 or y.nunique() < 2:
        return float("nan"), float("nan"), float("nan"), float("nan")
    r, pr = stats.pearsonr(x, y)
    s, ps = stats.spearmanr(x, y)
    return float(r), float(pr), float(s), float(ps)


def run(slots: dict, store: DataStore) -> Result:
    lt = store.table("lead_time_performance").copy()
    sm = store.table("supplier_master")[["supplier_id", "supplier_name"]]
    res = Result("leadtime_vs_delay", "Quoted lead time vs delay", headline="", data_used=REQ)
    n = len(lt)

    lt["calc_delay"] = lt.actual_lead_time_days - lt.quoted_lead_time_days
    mism = int((lt.calc_delay != lt.delay_days).sum())
    if mism:
        res.warnings.append(f"delay_days differs from (actual - quoted) in {mism} of {n} rows (max diff "
                            f"{int((lt.calc_delay - lt.delay_days).abs().max())} days). The delay_days column is used as the primary "
                            f"measure; the (actual - quoted) variant is shown as a robustness check.")
    lt["delay_pct"] = lt.delay_days / lt.quoted_lead_time_days * 100

    r, pr, s, ps = _corr(lt.quoted_lead_time_days, lt.delay_days)
    r2, pr2, s2, ps2 = _corr(lt.quoted_lead_time_days, lt.calc_delay)
    rp, prp, sp_, psp = _corr(lt.quoted_lead_time_days, lt.delay_pct)

    sup = (lt.groupby("supplier_id").agg(orders=("delay_days", "size"), avg_quoted=("quoted_lead_time_days", "mean"),
                                         avg_delay=("delay_days", "mean"), avg_delay_pct=("delay_pct", "mean"),
                                         pct_orders_late=("delay_days", lambda v: (v > 0).mean() * 100)).reset_index()
           .merge(sm, on="supplier_id"))
    rs, prs, ss, pss = _corr(sup.avg_quoted, sup.avg_delay)

    try:
        lt["quote_band"] = pd.qcut(lt.quoted_lead_time_days, 3, labels=["short", "medium", "long"], duplicates="drop")
    except ValueError:
        lt["quote_band"] = "all"
    band = (lt.groupby("quote_band", observed=True).agg(orders=("delay_days", "size"),
            quoted_min=("quoted_lead_time_days", "min"), quoted_max=("quoted_lead_time_days", "max"),
            avg_delay_days=("delay_days", "mean"), avg_delay_pct=("delay_pct", "mean"),
            pct_late=("delay_days", lambda v: (v > 0).mean() * 100)).round(2).reset_index())

    res.assumptions += [
        "Primary measure: Spearman rank correlation between quoted_lead_time_days and delay_days over all order rows "
        "(robust to outliers and the discrete, skewed delay distribution); Pearson shown alongside.",
        "Padding would show as a NEGATIVE relationship (longer quote -> less delay); chronic overpromising as POSITIVE "
        "(longer quote -> more delay). |rho| < 0.2 or p >= 0.05 is treated as no reliable relationship.",
        "Delay as % of quote is also tested, since a 10-day delay means different things on a 20-day vs 60-day quote.",
        "Order rows are treated as independent; supplier-level averages are tested separately to check that a few suppliers do not drive the result.",
    ]
    res.steps += [
        Step("Load", "lead_time_performance", f"{n} orders, {lt.supplier_id.nunique()} suppliers", "loaded"),
        Step("Order-level correlation", "Spearman / Pearson(quoted_lead_time_days, delay_days)", f"n={n}",
             f"rho={s:+.3f} (p={ps:.3f}); r={r:+.3f} (p={pr:.3f})"),
        Step("Relative delay", "Spearman(quoted, delay_days/quoted x 100)", f"n={n}", f"rho={sp_:+.3f} (p={psp:.3f})"),
        Step("Robustness: actual-quoted", "Spearman(quoted, actual - quoted)", f"n={n}", f"rho={s2:+.3f} (p={ps2:.3f})"),
        Step("Supplier-level", "Spearman(avg_quoted, avg_delay) per supplier", f"n={len(sup)}", f"rho={ss:+.3f} (p={pss:.3f})"),
    ]
    res.tables += [("Delay by quoted-lead-time band (terciles)", band),
                   ("Per-supplier averages", sup.sort_values("avg_quoted")[["supplier_id", "supplier_name", "orders", "avg_quoted",
                                                                          "avg_delay", "avg_delay_pct", "pct_orders_late"]].round(2))]
    if sup.orders.min() < 3:
        res.warnings.append(f"Some suppliers have very few orders (min {sup.orders.min()}); supplier-level averages are noisy.")
    res.warnings.append(f"Sample: {n} orders; correlation is not causation (e.g. product complexity may drive both quote and delay).")

    order_sig = (not pd.isna(s)) and ps < 0.05 and abs(s) >= 0.2
    sup_sig = (not pd.isna(ss)) and pss < 0.05 and abs(ss) >= 0.3
    if order_sig and s <= -0.2:
        verdict = "Longer quotes are associated with LESS delay - consistent with padding"
    elif order_sig and s >= 0.2:
        verdict = "Longer quotes are associated with MORE delay - consistent with chronic overpromising"
    elif sup_sig:
        d = "MORE" if ss > 0 else "LESS"
        verdict = (f"Mixed evidence: no relationship order-by-order, but suppliers that quote longer lead times are on average "
                   f"{d} delayed (supplier-level, n={len(sup)}). This leans towards "
                   f"{'overpromising' if ss > 0 else 'padding'} but rests on few suppliers, so treat it as a hypothesis")
        res.warnings.append("Order-level and supplier-level results disagree; the supplier-level signal may be driven by a few suppliers (Simpson-type effect).")
    else:
        verdict = "No reliable relationship - neither clear padding nor systematic overpromising"
    res.headline = (f"{verdict} (Spearman rho = {s:+.2f}, p = {ps:.3f}, n = {n}). "
                    f"Relative delay rho = {sp_:+.2f} (p = {psp:.3f}); supplier-level rho = {ss:+.2f} (p = {pss:.3f}). "
                    f"{(lt.delay_days > 0).mean() * 100:.0f}% of orders arrived late, mean delay {lt.delay_days.mean():.1f} days.")
    res.payload = {"n": n, "spearman_rho": s, "spearman_p": ps, "pearson_r": r, "pearson_p": pr,
                   "rel_spearman_rho": sp_, "rel_spearman_p": psp, "supplier_level_rho": ss, "supplier_level_p": pss,
                   "delay_mismatch_rows": mism, "pct_late": float((lt.delay_days > 0).mean() * 100),
                   "mean_delay": float(lt.delay_days.mean())}
    return res


register(Playbook(
    id="leadtime_vs_delay", kind="analytical", title="Quoted lead time vs delay days",
    description="Is there a relationship between quoted lead time days and delay days; do suppliers who quote longer "
                "lead times delay less padding or more chronic overpromising",
    examples=["Is there a relationship between quoted_lead_time_days and delay_days?",
              "Do suppliers who quote longer lead times delay less (padding) or more (chronic overpromising)?"],
    keywords=["quoted", "lead", "time", "delay", "days", "padding", "overpromising", "relationship", "correlation", "late"],
    requires=REQ, fill_slots=fill_slots, run=run))
