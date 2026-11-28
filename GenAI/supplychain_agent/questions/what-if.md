# Fill Rate What-If — Calculation Formulas

## Variable Glossary

| Variable                | Meaning                                                             | Source                               |
| ----------------------- | ------------------------------------------------------------------- | ------------------------------------ |
| `latest_fill_pct`       | Most recent quarter's fill rate for the supplier                    | `supplier_performance.fill_rate_pct` |
| `X`                     | The % change or threshold value given in the question               | user input                           |
| `new_fill_pct`          | Fill rate after applying the change                                 | calculated                           |
| `gap_pp`                | Difference between two fill rates, in percentage points             | calculated                           |
| `annual_ordered_qty`    | Total units ordered from the supplier in the trailing 12 months     | `po_details.ordered_qty`             |
| `avg_unit_cost`         | Average cost per unit, weighted by how much of each SKU was ordered | `sku_supplier_mapper.unit_cost`      |
| `extra_shortfall_units` | Extra units that would go unfulfilled due to the fill-rate change   | calculated                           |
| `exposure_value`        | Dollar value of that shortfall                                      | calculated                           |
| `threshold_pct`         | The minimum acceptable fill rate                                    | user input                           |
| `breach_count`          | Number of past quarters where fill rate was below threshold         | `supplier_performance`               |

> **Anchor "trailing 12 months" to `MAX(po_date)` in `po_details`, not to the real calendar date.** This is a static dataset — its most recent PO is dated **2026-07-27**. Use that as "today" for the 12-month lookback so the window isn't accidentally empty.

---

## Q1 — What if fill rate changes by X%?

**Step 1: Find the new fill rate**

```
new_fill_pct = latest_fill_pct × (1 + X/100)     # X = relative % change
new_fill_pct = latest_fill_pct + X               # X = percentage-point change
```

**Step 2: Find the gap**

```
gap_pp = latest_fill_pct − new_fill_pct
```

**Step 3: Find yearly order volume**

```
annual_ordered_qty = SUM(ordered_qty)
                      FROM po_details
                      WHERE supplier_id = <supplier>
                      AND po_date >= (MAX(po_date) in po_details) − 12 months
```

**Step 4: Find extra units short**

```
extra_shortfall_units = annual_ordered_qty × (gap_pp / 100)
```

**Step 5: Find the weighted average unit cost**

```
avg_unit_cost = weighted average of unit_cost
                (weight = each SKU's share of ordered_qty)
                FROM sku_supplier_mapper
                WHERE supplier_id = <supplier>
```

**Step 6: Find the dollar exposure**

```
exposure_value = extra_shortfall_units × avg_unit_cost
```

**Step 7: Find the impact on reliability score**

Confirmed against the data: `reliability_score = (otif_pct + fill_rate_pct) / 2`.

```
reliability_delta = gap_pp / 2
```

---

## Q2 — What if fill rate falls below threshold X%?

**Step 1: Find today's gap vs. threshold**

```
gap_pp = threshold_pct − latest_fill_pct
```

**Step 2: Count how often this has already happened**

```
breach_count = COUNT(period)
               FROM supplier_performance
               WHERE supplier_id = <supplier>
               AND fill_rate_pct < threshold_pct
```

`supplier_performance` covers **8 quarters** (2024-Q3 → 2026-Q2), so `breach_count` ranges from 0 to 8.

**Step 3a: Exposure if today's gap continued for a full year**

```
gap_value_runrate = annual_ordered_qty × (gap_pp / 100) × avg_unit_cost
```

**Step 3b: Exposure from all past breaches (more accurate historical total)**

```
gap_value_historical = SUM over each breached quarter i of:
                        ( ordered_qty_quarter_i × (gap_pp_quarter_i / 100) × avg_unit_cost )
```

> Use 3a to answer "what would this cost going forward." Use 3b to answer "what has this already cost us." They are not the same number — don't mix them.
