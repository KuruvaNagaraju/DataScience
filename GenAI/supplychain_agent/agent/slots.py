"""Deterministic slot extraction: entities (supplier/SKU) and numbers (X, threshold, direction)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher, get_close_matches

import pandas as pd

from .datastore import DataStore

_NUM = r"([+-]?\d+(?:\.\d+)?)"
_UP = r"increase[sd]?|rise[sn]?|rose|improve[sd]?|gain[s]?|grow[s]?|up|higher|better|boost(?:ed|s)?|climb[s]?"
_DOWN = r"decrease[sd]?|fall[s]?|fell|drop(?:s|ped)?|decline[sd]?|reduce[sd]?|lower(?:ed|s)?|down|worsen(?:s|ed)?|dip(?:s|ped)?|deteriorat\w*|degrade[sd]?"


@dataclass
class SupplierMatch:
    supplier_id: int | None
    supplier_name: str | None
    candidates: list[str] = field(default_factory=list)
    note: str | None = None


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", s.lower()).strip()


def resolve_supplier(text: str, store: DataStore) -> SupplierMatch:
    sm = store.table("supplier_master")
    ids = {int(i): n for i, n in zip(sm.supplier_id, sm.supplier_name)}

    # 1) explicit id mentioned
    found_ids = [int(m) for m in re.findall(r"\b\d{6}\b", text) if int(m) in ids]
    if len(set(found_ids)) == 1:
        return SupplierMatch(found_ids[0], ids[found_ids[0]])
    if len(set(found_ids)) > 1:
        return SupplierMatch(None, None, [f"{i} ({ids[i]})" for i in sorted(set(found_ids))],
                             "multiple supplier ids mentioned")

    # 2) full / partial name
    t = _norm(text)
    full = [i for i, n in ids.items() if _norm(n) in t]
    if len(full) == 1:
        return SupplierMatch(full[0], ids[full[0]])
    first = [i for i, n in ids.items()
             if len(_norm(n).split()[0]) >= 4 and re.search(rf"\b{re.escape(_norm(n).split()[0])}\b", t)]
    if len(first) == 1:
        return SupplierMatch(first[0], ids[first[0]], note="matched on first word of name")
    if len(first) > 1 or len(full) > 1:
        c = sorted(set(first + full))
        return SupplierMatch(None, None, [f"{i} ({ids[i]})" for i in c], "ambiguous supplier name")

    # 3) fuzzy over word n-grams (typos)
    words = t.split()
    grams = {" ".join(words[i:i + n]) for n in (1, 2, 3, 4) for i in range(len(words) - n + 1)}
    best, best_score = None, 0.0
    for i, n in ids.items():
        for g in grams:
            for target in (_norm(n), _norm(n).split()[0]):
                s = SequenceMatcher(None, g, target).ratio()
                if s > best_score and len(g) >= 4:
                    best, best_score = i, s
    if best is not None and best_score >= 0.88:
        return SupplierMatch(best, ids[best], note=f"fuzzy match (score {best_score:.2f})")

    near = get_close_matches(t, [_norm(n) for n in ids.values()], n=3, cutoff=0.3)
    return SupplierMatch(None, None, [n for n in ids.values() if _norm(n) in near] or list(ids.values())[:5],
                         "no supplier recognised")


def extract_change(text: str) -> dict:
    """Extract a signed change X, whether it is relative or percentage-point, and direction."""
    t = text.lower()
    out: dict = {"x": None, "direction": None, "mode": None, "mode_explicit": False}
    m = re.search(rf"(?:by|of|to)?\s*{_NUM}\s*(%|percent|percentage points?|pp|pts|points?)", t)
    if not m:
        return out
    val = float(m.group(1))
    unit = m.group(2)
    if re.search(r"percentage points?|\bpp\b|\bpts\b|\bpoints?\b", unit) or re.search(r"percentage[- ]points?|\bpp\b", t):
        out["mode"], out["mode_explicit"] = "pp", True
    elif re.search(r"\brelative(ly)?\b|\bproportional", t):
        out["mode"], out["mode_explicit"] = "relative", True
    else:
        out["mode"] = "relative"
    if val < 0:
        out["direction"] = "down"
    elif t[m.start() - 1:m.start()] == "+" or m.group(1).startswith("+"):
        out["direction"] = "up"
    else:
        before = t[: m.start()]
        up = list(re.finditer(rf"\b({_UP})\b", before))
        down = list(re.finditer(rf"\b({_DOWN})\b", before))
        both = re.search(r"increases?\s+or\s+decreases?|decreases?\s+or\s+increases?|goes?\s+up\s+or\s+down|change[sd]?|chang", before)
        if up and down and both:
            out["direction"] = "both"
        elif up and (not down or up[-1].start() > down[-1].start()):
            out["direction"] = "up"
        elif down:
            out["direction"] = "down"
        elif both:
            out["direction"] = "both"
        else:
            out["direction"] = "both"
    out["x"] = abs(val)
    return out


def extract_threshold(text: str) -> dict:
    t = text.lower()
    m = re.search(rf"(?:below|under|less than|lower than|beneath|threshold(?: of| at| is)?|minimum(?: of)?|drops? below|falls? below)\s*(?:the\s*)?(?:a\s*)?{_NUM}\s*(%|percent)?", t)
    if not m:
        return {"threshold": None}
    out = {"threshold": float(m.group(1)), "has_percent_sign": bool(m.group(2))}
    lb = re.search(r"(?:last|past|previous|trailing)\s+(\d+)\s+(quarters?|periods?|years?)", t)
    if lb:
        n = int(lb.group(1))
        out["lookback_quarters"] = n * 4 if lb.group(2).startswith("year") else n
    return out
