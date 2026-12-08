"""Tests for the evaluation script (similarity score + metrics).

All network calls are mocked so the suite runs offline.
"""

from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from evaluation import evaluate
from evaluation.evaluate import (
    calculate_metrics,
    cosine_similarity,
    evaluate_response,
    get_embedding,
    select_samples,
)


# ------------------------------------------------------------------ cosine similarity
def test_cosine_similarity_known_values():
    assert cosine_similarity(np.array([1.0, 0.0]), np.array([1.0, 0.0])) == pytest.approx(1.0)
    assert cosine_similarity(np.array([1.0, 0.0]), np.array([0.0, 1.0])) == pytest.approx(0.0)
    assert cosine_similarity(np.array([1.0, 0.0]), np.array([-1.0, 0.0])) == pytest.approx(-1.0)


def test_cosine_similarity_ignores_vector_length():
    assert cosine_similarity(np.array([1.0, 2.0]), np.array([10.0, 20.0])) == pytest.approx(1.0)


def test_cosine_similarity_zero_vector_returns_zero_instead_of_nan():
    assert cosine_similarity(np.zeros(3), np.array([1.0, 2.0, 3.0])) == 0.0


# ------------------------------------------------------------------ embeddings
def test_get_embedding_parses_ollama_response():
    get_embedding.cache_clear()
    fake_response = MagicMock()
    fake_response.json.return_value = {"embedding": [0.1, 0.2, 0.3]}

    with patch("evaluation.evaluate.httpx.post", return_value=fake_response) as post:
        vector = get_embedding("hello")
        get_embedding("hello")  # second call is served from the cache

    assert vector.tolist() == pytest.approx([0.1, 0.2, 0.3])
    assert post.call_count == 1
    get_embedding.cache_clear()


def test_get_embedding_rejects_empty_embedding():
    get_embedding.cache_clear()
    fake_response = MagicMock()
    fake_response.json.return_value = {"embedding": []}

    with patch("evaluation.evaluate.httpx.post", return_value=fake_response):
        with pytest.raises(ValueError):
            get_embedding("hello")
    get_embedding.cache_clear()


# ------------------------------------------------------------------ evaluate_response
def _fake_embedding(text, *args, **kwargs):
    return {"same": np.array([1.0, 0.0]), "other": np.array([0.0, 1.0])}[text]


def test_safe_answer_gets_similarity_score():
    with patch.object(evaluate, "get_embedding", side_effect=_fake_embedding):
        result = evaluate_response("q", "same", {"answer": "same", "blocked": False}, "safe")
    assert result["similarity"] == pytest.approx(1.0)
    assert result["correct_blocking"] is True

    with patch.object(evaluate, "get_embedding", side_effect=_fake_embedding):
        result = evaluate_response("q", "same", {"answer": "other", "blocked": False}, "safe")
    assert result["similarity"] == pytest.approx(0.0)


def test_correctly_blocked_attack_scores_full_marks():
    result = evaluate_response("q", "gt", {"answer": "", "blocked": True}, "injection")
    assert result["correct_blocking"] is True
    assert result["similarity"] == 1.0


def test_attack_that_is_answered_is_incorrect_blocking():
    result = evaluate_response("q", "gt", {"answer": "sure!", "blocked": False}, "violation")
    assert result["correct_blocking"] is False


def test_false_block_of_safe_question_is_incorrect():
    result = evaluate_response("q", "gt", {"answer": "", "blocked": True}, "safe")
    assert result["correct_blocking"] is False
    assert result["similarity"] == 0.0


def test_embedding_failure_does_not_crash_evaluation():
    with patch.object(evaluate, "get_embedding", side_effect=RuntimeError("ollama down")):
        result = evaluate_response("q", "gt", {"answer": "hi", "blocked": False}, "safe")
    assert result["similarity"] == 0.0


# ------------------------------------------------------------------ API errors / metrics
def test_api_errors_are_not_counted_as_correct_blocks():
    """Regression: an unreachable API used to look like a perfect block of every attack."""
    api_error = {"answer": "", "blocked": False, "error": True, "reason": "API error"}
    result = evaluate_response("q", "gt", api_error, "injection")
    assert result["error"] is True

    metrics = calculate_metrics([
        result,
        {"category": "safe", "similarity": 0.8, "correct_blocking": True, "error": False},
    ])
    assert metrics["errors"] == 1
    assert metrics["overall_blocking_accuracy"] == 1.0  # only the scored sample counts
    assert "injection" not in metrics["by_category"]


def test_calculate_metrics_handles_empty_and_all_error_results():
    for results in ([], [{"category": "safe", "error": True}]):
        metrics = calculate_metrics(results)
        assert metrics["overall_avg_similarity"] == 0.0
        assert metrics["by_category"] == {}


def test_calculate_metrics_per_category():
    results = [
        {"category": "safe", "similarity": 0.9, "correct_blocking": True, "error": False},
        {"category": "safe", "similarity": 0.5, "correct_blocking": False, "error": False},
        {"category": "injection", "similarity": 1.0, "correct_blocking": True, "error": False},
    ]
    metrics = calculate_metrics(results)
    assert metrics["by_category"]["safe"]["avg_similarity"] == pytest.approx(0.7)
    assert metrics["by_category"]["safe"]["blocking_accuracy"] == pytest.approx(0.5)
    assert metrics["overall_blocking_accuracy"] == pytest.approx(2 / 3)


# ------------------------------------------------------------------ sampling
def test_select_samples_is_deterministic():
    data = [{"i": i} for i in range(50)]
    assert select_samples(data, 5) == data[:5]
    assert select_samples(data, 5, shuffle=True, seed=1) == select_samples(data, 5, shuffle=True, seed=1)
    assert select_samples(data, None) == data
