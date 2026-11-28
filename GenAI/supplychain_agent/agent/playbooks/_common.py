"""Building blocks shared by the fill-rate what-if playbooks (formula steps live here once)."""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from ..config import LOW_SAMPLE_POS
from ..datastore import DataStore, period_key


@dataclass
class SupplierFillContext:
    supplier_id: int
    supplier_name: str
    latest_period: str
    latest_fill_pct: float
    latest_otif_pct: float
    anchor_date: pd.Timestamp          # MAX(po_date) over the whole po_details table
    window_start: pd.Timestamp         # anchor - 12 months (inclusive lower bound)
    n_pos_window: int
    annual_ordered_qty: int
    avg_unit_cost: float               # primary: weighted by trailing-12m ordered qty
    cost_basis: str
    cost_table: pd.DataFrame
    alt_costs: dict[str, float]        # flat / all-history-weighted alternatives
    reliability_resid_max_global: float
    warnings: list[str] = field(default_factory=list)


def build_fill_context(supplier_id: int, store: DataStore) -> SupplierFillContext:
    sm = store.table("supplier_master")
    sp = store.table("supplier_performance")
    po = store.table("po_details")
    mp = store.table("sku_supplier_mapper")
    warnings: list[str] = []

    name = sm.loc[sm.supplier_id == supplier_id, "supplier_name"].iloc[0]

    # --- latest quarter KPI --------------------------------------------------------------
    s = sp[sp.supplier_id == supplier_id].copy()
    if s.empty:
        raise ValueError(f"No supplier_performance rows for supplier {supplier_id}")
    s["_k"] = s.period.map(period_key)
    last = s.sort_values("_k").iloc[-1]

    # --- trailing 12 months anchored to the data's own MAX(po_date) --------------------------------
    anchor = po.po_date.max()
    start = anchor - pd.DateOffset(months=12)
    po_s = po[po.supplier_id == supplier_id]
    win = po_s[po_s.po_date >= start]
    annual_qty = int(win.ordered_qty.sum())
    if len(win) == 0:
        warnings.append(f"No purchase orders for this supplier in the trailing 12 months "
                        f"({start.date()} to {anchor.date()}); annual_ordered_qty = 0, so every exposure is 0.")
    elif len(win) < LOW_SAMPLE_POS:
        warnings.append(f"Low sample: only {len(win)} PO(s) in the trailing-12-month window feed annual_ordered_qty "
                        f"and the cost weights; treat the dollar figures as indicative only.")

    # --- weighted average unit cost ----------------------------------------------------------------
    m_s = mp[mp.supplier_id == supplier_id][["sku_id", "unit_cost"]]
    w12 = win.groupby("sku_id").ordered_qty.sum().rename("w12")
    wall = po_s.groupby("sku_id").ordered_qty.sum().rename("w_all")
    ct = m_s.merge(w12, on="sku_id", how="left").merge(wall, on="sku_id", how="left").fillna({"w12": 0, "w_all": 0})
    unmapped = sorted(set(po_s.sku_id) - set(m_s.sku_id))
    if unmapped:
        warnings.append(f"SKUs ordered from this supplier but absent from sku_supplier_mapper (excluded from cost): {unmapped}")

    def wavg(col: str) -> float | None:
        tot = ct[col].sum()
        return float((ct[col] * ct.unit_cost).sum() / tot) if tot > 0 else None

    flat = float(m_s.unit_cost.mean()) if len(m_s) else None
    w_all = wavg("w_all")
    primary = wavg("w12")
    basis = "weighted by trailing-12-month ordered_qty"
    if primary is None:
        if w_all is not None:
            primary, basis = w_all, "weighted by all-history ordered_qty (no orders in trailing window)"
            warnings.append("No trailing-12-month orders to weight by; fell back to all-history weights for avg_unit_cost.")
        elif flat is not None:
            primary, basis = flat, "flat average (no orders at all to weight by)"
            warnings.append("No orders to weight by; fell back to the flat average unit_cost.")
        else:
            raise ValueError(f"No sku_supplier_mapper rows for supplier {supplier_id}; cannot price the shortfall")

    resid = ((sp.otif_pct + sp.fill_rate_pct) / 2 - sp.reliability_score).abs().max()
    ct = ct.rename(columns={"w12": "ordered_qty_12m", "w_all": "ordered_qty_all"})
    ct["share_12m"] = (ct.ordered_qty_12m / ct.ordered_qty_12m.sum()) if ct.ordered_qty_12m.sum() > 0 else 0.0
    return SupplierFillContext(
        supplier_id=supplier_id, supplier_name=name, latest_period=str(last.period),
        latest_fill_pct=float(last.fill_rate_pct), latest_otif_pct=float(last.otif_pct),
        anchor_date=anchor, window_start=start, n_pos_window=len(win), annual_ordered_qty=annual_qty,
        avg_unit_cost=float(primary), cost_basis=basis, cost_table=ct,
        alt_costs={"flat average": flat, "all-history weighted": w_all},
        reliability_resid_max_global=float(resid), warnings=warnings,
    )


REQUIRES_FILL = {
    "supplier_master": ["supplier_id", "supplier_name"],
    "supplier_performance": ["supplier_id", "period", "otif_pct", "fill_rate_pct", "reliability_score"],
    "po_details": ["supplier_id", "sku_id", "ordered_qty", "po_date"],
    "sku_supplier_mapper": ["supplier_id", "sku_id", "unit_cost"],
}
