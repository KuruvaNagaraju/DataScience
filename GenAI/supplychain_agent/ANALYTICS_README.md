# Agentic AI for Supply Chain Q&A

## Context

We have questions under the `/question` folder, consisting of both **analytical** and **what-if scenario** question samples. We also have tables defined in `supply_chain_mock_data.xlsx`. The task is to build an **Agentic AI** that can answer these given user queries. For testing, you can create additional sample queries as well.

## Objective

Build an agent that takes a natural-language question about the supply chain data (analytical or what-if), figures out which table(s) and columns it needs, performs the correct calculation, and returns a clear, correctly-labeled answer — not just a number, but the reasoning and formula behind it.

## Data Provided

`supply_chain_mock_data.xlsx` contains 5 sheets. Do not change the schema.

| Sheet                   | Key columns                                                                                                                      | Used for                                                 |
| ----------------------- | -------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------- |
| `supplier_master`       | `supplier_id`, `supplier_name`, `category`, `region`, `contract_terms`, `risk_tier`                                              | Supplier identity and risk classification                |
| `sku_supplier_mapper`   | `sku_id`, `supplier_id`, `is_primary`, `unit_cost`, `moq`                                                                        | Which suppliers can fulfill which SKUs, and at what cost |
| `po_details`            | `supplier_id`, `po_number`, `sku_id`, `ordered_qty`, `received_qty`, `po_date`, `promised_delivery_date`, `actual_delivery_date` | Order volume, shortfall, and on-time delivery            |
| `supplier_performance`  | `supplier_id`, `period`, `otif_pct`, `fill_rate_pct`, `defect_rate_pct`, `reliability_score`                                     | Quarterly KPI trends per supplier                        |
| `lead_time_performance` | `supplier_id`, `sku_id`, `quoted_lead_time_days`, `actual_lead_time_days`, `period`, `order_date`, `delay_days`                  | Quoted vs. actual lead time and delay patterns           |

All five sheets are joinable on `supplier_id` and/or `sku_id`, so a single question may require pulling from more than one sheet.

## Question Types

### 1. Analytical questions (`/question/analytical-question.md`)

Descriptive/diagnostic questions answered directly from the data — comparisons, correlations, aggregations. Example: _"Does risk_tier in supplier_master actually predict reliability_score in supplier_performance?"_

### 2. What-if scenario questions (`/question/what-if.md`)

Hypothetical/simulation questions that apply a change (a % shift, a threshold) to current data and project the impact. Example: _"What if the fill rate of `<supplier>` increases or decreases by X%?"_

Each what-if question in the folder comes with its own step-by-step calculation formula. Your agent should be implemented with a scalable **harness** that applies these formulas correctly and consistently — not approximate or shortcut them.

## What the Agent Needs to Do

1. **Parse the question** — identify the question type (analytical vs. what-if), the entities involved (supplier, SKU, threshold, X%), and which formula/logic applies.
2. **Resolve ambiguity explicitly** — several of the provided formulas have known ambiguity points (e.g., "X%" as relative vs. percentage-point change, whether "trailing 12 months" anchors to the data's own max date or the real calendar date, flat vs. volume-weighted average unit cost). The agent should state which interpretation it used, not silently pick one.
3. **Pull the correct data** — query only the columns/sheets relevant to the question, joined correctly on `supplier_id`/`sku_id`.
4. **Compute the answer** — follow the given formula steps in order; show the intermediate values (not just the final number) so the answer is auditable.
5. **Flag data limitations** — e.g., if a calculation is being run on a supplier with very few records, or if a historical count exceeds what the data actually contains, the agent should say so rather than returning a confidently wrong number.

## Testing Expectations

The two files under `/question` are your starting sample set — not the full test suite. As part of this assignment, you're expected to:

- Write additional analytical and what-if questions of your own, covering edge cases (e.g., a supplier with only one SKU, a threshold no supplier has ever breached, a SKU with no secondary supplier).
- Verify your agent's output against a manual calculation for each test question.
- Include your test questions and expected answers alongside your submission so we can re-run them.

## Deliverables

- The agent implementation (code).
- Your additional test questions and their expected answers.
- A short write-up of your approach/architecture and why it suits best of other approaches and their pros and cons.

## Evaluation Criteria

- **Correctness** — does the agent apply the right formula to the right data, and does the math check out?
- **Transparency** — can someone unfamiliar with the question trace how the agent got its answer?
- **Robustness** — does it handle questions outside the two sample files, and does it flag its own assumptions/limitations instead of guessing silently?
- **Data grounding** — does it only use what's actually in the tables, rather than inventing values?

## Approach constraint

We need to build an MVP with scalable low-level architecture that works for 1000s of queries with 100s of data table schema and avoid the typical tools-listing + ReAct-style agentic loop pattern. Design a scalable, deterministic harness instead — one that resolves intent and formula selection upfront rather than relying on iterative tool-call reasoning at runtime.

## Out of scope

- Authentication/Authorization
- UI
- CI/CD pipeline setup or Deployment
- Model fine-tuning or training
- Monitoring, logging, or observability infrastructure. **Note** Basic logging can be implemented
