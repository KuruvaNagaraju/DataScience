"""Run:  pytest -q   (agent output is compared with expectations derived from tests/manual_check.py)"""
import pytest
import checks as c


@pytest.mark.parametrize("case", c.CASES, ids=[x["id"] for x in c.CASES])
def test_case(case):
    c.run_case(case)


def test_interpretation_is_stated():
    c.interpretation_is_stated()


def test_pp_vs_relative_differ():
    c.pp_vs_relative_differ()


def test_runrate_and_historical_not_mixed():
    c.runrate_and_historical_not_mixed()


def test_deterministic():
    c.deterministic()


def test_schema_drift_is_refused(tmp_path):
    c.schema_drift_is_refused(tmp_path)


def test_llm_planner_is_validated_and_optional():
    c.llm_planner_is_validated_and_optional()
