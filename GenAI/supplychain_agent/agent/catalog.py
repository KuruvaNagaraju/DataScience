"""Semantic catalog: the single declarative description of the data estate.

At 100s of tables this would be generated/loaded from a metadata store; here it
is a Python literal. Playbooks declare which (table, columns) they need and the
harness validates those against this catalog *before* touching any data, so
schema drift fails fast with a precise message instead of a wrong number.
"""
#from __future__ import annotations

from dataclasses import dataclass, field

TABLES: dict(str, dict) = {
    "supplier_master": {
        "description": "Supplier identity and risk classification",
        "columns": ["supplier_id", "supplier_name", "category", "region", "contract_terms", "risk_tier"],
    },
    "sku_supplier_mapper": {
        "description": "Which suppliers can fulfil which SKUs, at what cost and MOQ",
        "columns": ["sku_id", "supplier_id", "is_primary", "unit_cost", "moq"],
    },
    "po_details": {
        "description": "Purchase orders: volume, shortfall and delivery dates",
        "columns": ["supplier_id", "po_number", "sku_id", "ordered_qty", "received_qty",
                    "po_date", "promised_delivery_date", "actual_delivery_date"],
    },
    "supplier_performance": {
        "description": "Quarterly KPIs per supplier",
        "columns": ["supplier_id", "period", "otif_pct", "fill_rate_pct", "defect_rate_pct", "reliability_score"],
    },
    "lead_time_performance": {
        "description": "Quoted vs actual lead time per supplier/SKU order",
        "columns": ["supplier_id", "sku_id", "quoted_lead_time_days", "actual_lead_time_days",
                    "period", "order_date", "delay_days"],
    },
}

# Entity types the router can link from free text.
ENTITIES = {
    "supplier": {"table": "supplier_master", "id_col": "supplier_id", "name_col": "supplier_name"},
    "sku": {"table": "sku_supplier_mapper", "id_col": "sku_id", "name_col": None},
}

JOIN_KEYS = ["supplier_id", "sku_id"]


class SchemaError(Exception):
    pass


def validate_requirements(requires: dict(str, list(str)), loaded_columns: dict(str, list(str))) -> None:
    """Raise SchemaError if any required table/column is missing from the loaded data."""
    problems = []
    for table, cols in requires.items():
        if table not in loaded_columns:
            problems.append(f"table '{table}' missing")
            continue
        missing = [c for c in cols if c not in loaded_columns[table]]
        if missing:
            problems.append(f"table '{table}' missing columns {missing}")
    if problems:
        raise SchemaError("; ".join(problems))
