# Supply-chain Q&A agent (deterministic harness)

Answers analytical and what-if questions about `data/supply_chain_mock_data.xlsx`, shows the formula,
the intermediate values, the interpretation it chose, and any data limitations. **No ReAct / tool-listing loop**:
intent and formula are resolved up front, arithmetic is plain Python.

## Quick start (Python 3.10+)

```bash
# Mac setup
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# Windows setup
py -3.11 -m venv supply_env

Set-ExecutionPolicy -Scope Process Bypass

.\supply_env\Scripts\Activate.ps1

python -m pip install --upgrade pip

python -m pip install -r requirements.txt

# ask one question
python -m agent.cli "What if the fill rate of Falcon Component Works falls below 90%?"

# run the provided sample questions
python -m agent.cli --file questions/analytical-question.md
python -m agent.cli --file questions/whatif-sample-questions.md

# interactive, machine-readable output, list playbooks
python -m agent.cli -i
python -m agent.cli --json "What if supplier 200073 fill rate drops by 5 percentage points?"
python -m agent.cli --list

# tests (27 checks vs an independent manual calculator)
python tests/run_tests.py        # stdlib only
pytest -q                        # same checks via pytest
```

The agent works fully offline. Optional: `pip install anthropic`, then `export ANTHROPIC_API_KEY=...` and
`AGENT_USE_LLM=1` to let one single-shot LLM call pick the playbook (see `agent/llm.py`); all maths stays deterministic.

## Layout

```
agent/
  catalog.py        declarative table/column catalog + schema validation
  datastore.py      lazy table loading, explicit type normalisation
  slots.py          supplier/SKU entity resolution, X / threshold / direction / pp-vs-relative extraction
  router.py         BM25 retrieval over playbook cards (sublinear, constant prompt size)
  harness.py        route -> fill slots -> validate schema -> run formula -> render (+ result cache)
  playbooks/        one module per question family (formula steps implemented once, in order)
  render.py         auditable text / JSON output
  llm.py            OPTIONAL single-shot planner (validated, falls back to rules)
tests/
  manual_check.py   independent plain-Python/openpyxl calculator (no pandas, no agent code)
  test_questions.json / EXPECTED_ANSWERS.md   21 test questions + expected answers
  checks.py, run_tests.py, test_agent.py
questions/          the provided samples + extra what-if questions
WRITEUP.md          approach, architecture, trade-offs
```

## Adding a new question family

Create `agent/playbooks/my_playbook.py` with a `Playbook(...)` (description + examples for routing, `requires`
tables/columns, a `fill_slots` function, a `run` function returning a `Result`) and add it to
`agent/playbooks/__init__.py`. Add a case to `tests/generate_expected.py`. Nothing else changes.

## Answer anatomy

Every answer contains: the headline answer; **Interpretation & assumptions** (e.g. relative vs percentage-point X,
anchor of "trailing 12 months", cost weighting); **Calculation** (formula, substituted values, result per step);
supporting tables (including a sensitivity table for ambiguous choices); **Data limitations / flags**; and **Data used**.
If a question cannot be answered the status is `needs_clarification` or `unsupported` and no number is invented.
