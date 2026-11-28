"""INDEPENDENT manual calculator: plain Python + openpyxl only (no pandas, no agent code).

It re-implements the formulas in questions/what-if.md line by line, so agreement with the agent
is evidence of correctness rather than of shared code. Run:  python tests/manual_check.py 200073 5
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook

DATA = Path(__file__).resolve().parent.parent / "data" / "supply_chain_mock_data.xlsx"


def _sheet(name):
    wb = load_workbook(DATA, read_only=True, data_only=True)
    rows = list(wb[name].iter_rows(values_only=True))
    hdr = rows[0]
    out = [dict(zip(hdr, r)) for r in rows[1:] if r[0] is not None]
    for r in out:  # workbook stores supplier_id as text
        if "supplier_id" in r:
            r["supplier_id"] = int(str(r["supplier_id"]).strip())
    return out


def _d(v):
    return v if isinstance(v, datetime) else datetime.fromisoformat(str(v))


def _minus_12_months(d: datetime) -> datetime:
    try:
        return d.replace(year=d.year - 1)
    except ValueError:  # 29 Feb
        return d.replace(year=d.year - 1, day=28)


def _pk(p):
    y, q = p.split("-Q")
    return int(y), int(q)


def _qlabel(d):
    return f"{d.year}-Q{(d.month - 1) // 3 + 1}"


def context(sid: int):
    perf = sorted([r for r in _sheet("supplier_performance") if r["supplier_id"] == sid], key=lambda r: _pk(r["period"]))
    po_all = _sheet("po_details")
    anchor = max(_d(r["po_date"]) for r in po_all)
    start = _minus_12_months(anchor)
    mine = [r for r in po_all if r["supplier_id"] == sid]
    win = [r for r in mine if _d(r["po_date"]) >= start]
    annual = sum(r["ordered_qty"] for r in win)
    cost = {r["sku_id"]: r["unit_cost"] for r in _sheet("sku_supplier_mapper") if r["supplier_id"] == sid}
    qty = {}
    for r in win:
        qty[r["sku_id"]] = qty.get(r["sku_id"], 0) + r["ordered_qty"]
    tot = sum(qty.get(k, 0) for k in cost)
    if tot:
        avg = sum(qty.get(k, 0) * c for k, c in cost.items()) / tot
    else:  # fallback: all-history weights
        allq = {}
        for r in mine:
            allq[r["sku_id"]] = allq.get(r["sku_id"], 0) + r["ordered_qty"]
        t2 = sum(allq.get(k, 0) for k in cost)
        avg = sum(allq.get(k, 0) * c for k, c in cost.items()) / t2 if t2 else sum(cost.values()) / len(cost)
    return perf, mine, annual, avg, len(win)


def fill_change(sid: int, x_signed: float, mode: str = "relative") -> dict:
    perf, _, annual, avg, nwin = context(sid)
    latest = perf[-1]["fill_rate_pct"]
    new = latest * (1 + x_signed / 100) if mode == "relative" else latest + x_signed
    new = min(100.0, max(0.0, new))
    gap = latest - new
    extra = annual * (gap / 100)
    return {"latest_fill_pct": latest, "new_fill_pct": new, "gap_pp": gap, "annual_ordered_qty": annual,
            "extra_shortfall_units": extra, "avg_unit_cost": avg, "exposure_value": extra * avg,
            "reliability_delta": gap / 2, "n_pos_window": nwin}


def threshold(sid: int, thr: float) -> dict:
    perf, mine, annual, avg, nwin = context(sid)
    latest = perf[-1]["fill_rate_pct"]
    gap = thr - latest
    breached = [r for r in perf if r["fill_rate_pct"] < thr]
    qq = {}
    for r in mine:
        k = _qlabel(_d(r["po_date"]))
        qq[k] = qq.get(k, 0) + r["ordered_qty"]
    hist = sum(qq.get(r["period"], 0) * ((thr - r["fill_rate_pct"]) / 100) * avg for r in breached)
    return {"latest_fill_pct": latest, "gap_pp": gap, "breach_count": len(breached), "annual_ordered_qty": annual,
            "avg_unit_cost": avg, "gap_value_runrate": annual * (max(gap, 0) / 100) * avg, "gap_value_historical": hist}


def dual_source() -> dict:
    by = {}
    for r in _sheet("sku_supplier_mapper"):
        by.setdefault(r["sku_id"], []).append(r)
    n = cheaper = moq_higher = 0
    prem = []
    for rows in by.values():
        if len(rows) != 2:
            continue
        p = [r for r in rows if r["is_primary"] in (True, 1, "TRUE")][0]
        s = [r for r in rows if r["is_primary"] not in (True, 1, "TRUE")][0]
        n += 1
        cheaper += p["unit_cost"] < s["unit_cost"]
        moq_higher += s["moq"] > p["moq"]
        prem.append((s["unit_cost"] / p["unit_cost"] - 1) * 100)
    prem.sort()
    med = prem[n // 2] if n % 2 else (prem[n // 2 - 1] + prem[n // 2]) / 2
    return {"n_dual": n, "primary_cheaper": cheaper, "moq_secondary_higher": moq_higher,
            "mean_premium_pct": sum(prem) / n, "median_premium_pct": med}


def _ranks(v):
    order = sorted(range(len(v)), key=lambda i: v[i])
    r = [0.0] * len(v)
    i = 0
    while i < len(v):
        j = i
        while j + 1 < len(v) and v[order[j + 1]] == v[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return r


def spearman(a, b):
    ra, rb = _ranks(a), _ranks(b)
    ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
    num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    den = (sum((x - ma) ** 2 for x in ra) * sum((y - mb) ** 2 for y in rb)) ** 0.5
    return num / den


def risk_vs_reliability() -> dict:
    tier = {r["supplier_id"]: r["risk_tier"] for r in _sheet("supplier_master")}
    acc = {}
    for r in _sheet("supplier_performance"):
        acc.setdefault(r["supplier_id"], []).append(r["reliability_score"])
    means = {s: sum(v) / len(v) for s, v in acc.items()}
    order = {"Low": 1, "Medium": 2, "High": 3}
    ids = sorted(means)
    rho = spearman([order[tier[s]] for s in ids], [means[s] for s in ids])
    tm = {}
    for t in order:
        v = [means[s] for s in ids if tier[s] == t]
        tm[t] = sum(v) / len(v)
    inv = sum(1 for a in ids for b in ids if order[tier[a]] < order[tier[b]] and means[a] < means[b])
    tot = sum(1 for a in ids for b in ids if order[tier[a]] < order[tier[b]])
    return {"spearman_rho": rho, "tier_means": tm, "inverted_pairs": inv, "cross_tier_pairs": tot}


def leadtime() -> dict:
    rows = _sheet("lead_time_performance")
    rho = spearman([r["quoted_lead_time_days"] for r in rows], [r["delay_days"] for r in rows])
    return {"n": len(rows), "spearman_rho": rho,
            "pct_late": 100 * sum(r["delay_days"] > 0 for r in rows) / len(rows),
            "mean_delay": sum(r["delay_days"] for r in rows) / len(rows)}


if __name__ == "__main__":
    sid, x = int(sys.argv[1]), float(sys.argv[2])
    print("relative:", fill_change(sid, x, "relative"))
    print("pp      :", fill_change(sid, x, "pp"))
