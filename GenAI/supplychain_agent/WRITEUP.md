# Approach and architecture

## 1. The problem in one paragraph

Questions arrive as free text, but the answers must follow *fixed, auditable formulas* over joined tables, with
ambiguities stated rather than silently resolved. The scale constraint (1000s of queries, 100s of table schemas, no
tool-listing + ReAct loop) rules out an agent that discovers its way to the answer at runtime. The design therefore
moves every decision that can be made *before* execution into data and code, and leaves only language understanding
as the fuzzy step.

## 2. Architecture: resolve upfront, then execute deterministically

```
question
   |
   v
[1] ROUTER  BM25 over playbook cards (description + examples + keywords)  -> ranked shortlist (top-5)
   |
   v
[2] SLOT FILLER  per candidate: entity linking (supplier id / name / fuzzy), X, direction, pp-vs-relative,
   |             threshold, look-back. First candidate whose required slots are complete AND unambiguous wins.
   v
[3] SCHEMA GATE  playbook.requires {table: [columns]} validated against the catalog/loaded data. Drift => refuse.
   |
   v
[4] PLAYBOOK  pure function (slots, data) -> Result: ordered formula steps with intermediate values,
   |          assumptions, sensitivity tables, data-limitation flags, machine-readable payload.
   v
[5] RENDERER  text or JSON.  Results cached on (playbook, slots).
```

Key properties:

- **Deterministic.** Same question + same data = same answer. The LLM (optional, `llm.py`) is confined to one
  structured-output call that picks a playbook id from the shortlist; its output is validated against the shortlist and
  discarded if invalid. Numbers never come from a model.
- **No runtime tool loop.** There is no list of N tools in a prompt and no think-act-observe iteration. Per-query cost
  is one retrieval + one slot pass + one computation, independent of catalog size.
- **Formula fidelity by construction.** Each formula step from `what-if.md` is one line of code with a matching
  `Step(label, formula, values, result)` in the output, in the original order, so a reader can check the answer against
  the spec line by line.
- **Explicit ambiguity handling.** Choices are printed in the answer and the ambiguous ones are quantified in a
  sensitivity table (see section 4).
- **Fails loudly.** Unknown supplier, missing X, threshold outside 0-100, schema drift, out-of-scope question, or a
  request for more history than exists all produce a clarification/refusal or a flag, never a confident number.

## 3. Scaling to 1000s of queries and 100s of schemas

| Concern | Mechanism in this MVP | What changes at scale |
|---|---|---|
| Many question families | Playbook registry; BM25 inverted index (sublinear) | Same index; shard by domain; add an embedding re-ranker if vocabulary overlap becomes a problem |
| Many tables | Catalog declares tables/columns; playbooks declare `requires`; tables load lazily, only if used | Catalog from a metadata store; DuckDB/Parquet instead of in-memory pandas; column pruning at load |
| Many queries | Pure functions + result cache; no per-query LLM loop | Shared cache (Redis), stateless workers; optional LLM call is one cheap request with a constant-size shortlist prompt |
| Entity linking | Name/id index over `supplier_master`; fuzzy fallback | Per-entity inverted index / trigram index built from catalog-declared entity columns |
| Onboarding a question | One module + one test case | Same; templates for formula families (e.g. "metric change what-if") to cut boilerplate |

## 4. Ambiguities and the interpretation chosen

| Ambiguity (from the assignment) | Default | Why | Where it is surfaced |
|---|---|---|---|
| X% relative vs percentage points | Relative, unless the question says "percentage points"/"pp" | "X%" literally reads as relative; Step 1 lists it first | Assumptions + sensitivity table shows the other reading |
| "Trailing 12 months" anchor | `MAX(po_date)` of the whole table (2026-07-27), lower bound inclusive | Mandated by the spec; real calendar date would give an empty window | Assumptions list the exact window |
| Flat vs volume-weighted avg unit cost | Weighted by the supplier's trailing-12-month ordered qty per SKU | Spec says weighted by ordered_qty share; same window as `annual_ordered_qty` keeps the maths consistent | Sensitivity table shows flat and all-history-weighted |
| No orders in window | Fall back to all-history weights, then flat; annual qty stays 0 | Cost still needs a price; exposure is 0 and flagged | Warning |
| Direction not stated | Evaluate both +X and -X | The sample phrasing is "increases or decreases" | Assumption line |
| New fill rate outside 0-100 | Capped; uncapped value shown | Fill rate is physically bounded | Warning |
| "Below" threshold | Strict `<` | Spec formula uses `<` | Assumption |
| Latest fill already above threshold | Run-rate exposure 0; raw gap printed negative | Gap formula would otherwise produce a negative cost | Warning |
| Run-rate (3a) vs historical (3b) | Reported separately, never summed | Spec says they answer different questions | Assumption + test |
| Quarter labels | Calendar quarters | Verified: every `lead_time_performance.period` matches the calendar quarter of its `order_date` | Assumption |

## 5. Data issues the agent found and reports

- `reliability_score` equals `(otif + fill)/2` only approximately (max deviation 0.8 points), so the Step 7 delta is
  flagged as an estimate.
- `delay_days` differs from `actual - quoted` in 29 of 105 lead-time rows (by up to 10 days); the column is used as given, the alternative
  appears as a robustness check, and the mismatch is flagged.
- Some suppliers have 0 (Orion) or 1 (Harbor Point, Silverline) PO in the trailing window, so annual volume and
  dollar exposure are tiny or zero; flagged as low sample.
- Breached quarters with no POs in `po_details` contribute $0 to historical exposure; this is flagged because the true
  cost is unknown, not zero.
- The workbook stores `supplier_id` as text in every sheet; the data layer normalises types explicitly so behaviour
  does not depend on the pandas version.

## 6. Why this approach versus the alternatives

| Approach | Pros | Cons for this assignment |
|---|---|---|
| **Deterministic harness (chosen)** | Reproducible; formula fidelity; cheap per query; testable; easy to audit; scales by adding playbooks; LLM optional | Every new question *family* needs a playbook; novel question shapes are refused rather than improvised |
| ReAct / tool-calling loop | Flexible; handles unforeseen questions | Non-deterministic; latency and cost multiply with steps; prompt grows with tool count (breaks at 100s of tables); formula can drift between runs; hard to test |
| Text-to-SQL | Generic; scales to many tables | Formulas are multi-step with ambiguity decisions (anchor date, weighting, caps) that SQL generation tends to approximate or silently choose; needs heavy schema linking; correctness varies per run |
| LLM writes pandas code (code interpreter) | Very flexible | Same drift risk plus code-execution sandboxing; hard to guarantee the stated formula was followed |
| RAG over table descriptions + LLM answers | Simple | Numbers come from the model, not from computation; not auditable |
| Fine-tuned model | Could internalise formulas | Out of scope; still unverifiable arithmetic |

The harness is a hybrid in the useful direction: language is the only fuzzy step, and it is isolated, validated and
optional. Flexibility is added by adding playbooks, or later by letting an LLM *propose* a new playbook that a human
reviews, never by letting it compute at runtime.

## 7. Limitations and honest notes

- Router and slot extraction are rule-based and tuned to the phrasings in the assignment plus reasonable variants;
  unusual phrasing yields a clarification request, not a guess. The optional LLM planner exists for that case, but it
  was only unit-tested with a fake client (no network in the build environment), so test it against the live API
  before relying on it.
- Fuzzy supplier matching uses `difflib` (threshold 0.88); at 1000s of entities use a proper index.
- Statistics on 15 suppliers / 105 orders are low-powered; analytical answers say so and report p-values as indicative.
- Currency is assumed to be dollars, as in the formula glossary; the data has no currency column.
- Out of scope per the brief: auth, UI, deployment, monitoring (basic logging only; set `AGENT_LOG=INFO`).
