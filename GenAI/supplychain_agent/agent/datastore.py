"""Lazy, read-only data access. Only tables a playbook declares are ever loaded."""
from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

from .catalog import TABLES, SchemaError, validate_requirements

log = logging.getLogger("agent.datastore")

_DATE_COLS = {
    "po_details": ["po_date", "promised_delivery_date", "actual_delivery_date"],
    "lead_time_performance": ["order_date"],
}


def period_key(period: str) -> tuple[int, int]:
    """'2026-Q2' -> (2026, 2). Sortable and robust to lexical quirks."""
    year, q = str(period).upper().split("-Q")
    return int(year), int(q)


def quarter_label(ts: pd.Timestamp) -> str:
    return f"{ts.year}-Q{ts.quarter}"


class DataStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        if not self.path.exists():
            raise FileNotFoundError(f"Data file not found: {self.path}")
        xl = pd.ExcelFile(self.path)
        self._sheet_names = xl.sheet_names
        # header-only read to learn columns without loading all rows
        self.columns = {s: list(pd.read_excel(xl, sheet_name=s, nrows=0).columns) for s in self._sheet_names}
        self._cache: dict[str, pd.DataFrame] = {}
        log.info("DataStore opened %s with sheets %s", self.path, self._sheet_names)

    def check(self, requires: dict[str, list[str]]) -> None:
        validate_requirements(requires, self.columns)

    @staticmethod
    def _normalise(df: pd.DataFrame) -> pd.DataFrame:
        if "supplier_id" in df:
            df["supplier_id"] = pd.to_numeric(df["supplier_id"].astype(str).str.strip(), errors="raise").astype("int64")
        if "sku_id" in df:
            df["sku_id"] = df["sku_id"].astype(str).str.strip()
        if "is_primary" in df and df["is_primary"].dtype != bool:
            df["is_primary"] = df["is_primary"].astype(str).str.strip().str.lower().isin({"true", "1", "yes", "y"})
        return df

    def table(self, name: str) -> pd.DataFrame:
        if name not in TABLES:
            raise SchemaError(f"Table '{name}' is not in the catalog")
        if name not in self._cache:
            # read IDs as text first, then normalise explicitly: results must not depend on the pandas
            # version's type inference (the workbook stores supplier_id as text in every sheet).
            df = pd.read_excel(self.path, sheet_name=name, dtype={"supplier_id": str, "sku_id": str})
            df = self._normalise(df)
            for c in _DATE_COLS.get(name, []):
                df[c] = pd.to_datetime(df[c])
            self._cache[name] = df
            log.info("Loaded table %s (%d rows)", name, len(df))
        return self._cache[name].copy()
