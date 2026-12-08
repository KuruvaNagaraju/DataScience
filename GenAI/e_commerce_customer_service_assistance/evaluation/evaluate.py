import json
import random
import sys
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional
import numpy as np
import httpx

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

# ``noqa`` - the import must come after the sys.path tweak above (lint rule E402).
from app.config import OLLAMA_BASE_URL, EMBEDDING_MODEL, PHOENIX_ENDPOINT, PHOENIX_ENABLED, PHOENIX_API_KEY  # noqa: E402

# Initialize Phoenix tracing if enabled
tracer = None
if PHOENIX_ENABLED:
    try:
        from phoenix.otel import register
        from opentelemetry import trace
        
        # Register Phoenix tracer
        tracer_provider = register(
            project_name="customer-service-evaluation",
            endpoint=f"{PHOENIX_ENDPOINT}/v1/traces",
            headers={"authorization": f"Bearer {PHOENIX_API_KEY}"} if PHOENIX_API_KEY else None,
        )
        
        # Get tracer for custom spans
        tracer = trace.get_tracer(__name__)
        
        print(f"Phoenix tracing enabled for evaluation. Endpoint: {PHOENIX_ENDPOINT}")
    except Exception as e:
        print(f"Warning: Failed to initialize Phoenix tracing: {e}")
        tracer = None


def load_dataset(filepath: str = "data/qa_dataset.json") -> List[Dict]:
    """Load the Q&A dataset from JSON file."""
    with open(filepath, "r") as f:
        return json.load(f)


# Embeddings are cached. Ground-truth answers repeat across runs/duplicated dataset
# rows, and every embedding is a network round-trip to Ollama, so caching cuts evaluation time.
@lru_cache(maxsize=1024)
def get_embedding(text: str, base_url: str = OLLAMA_BASE_URL, model: str = EMBEDDING_MODEL) -> np.ndarray:
    """
    Get embedding vector for text using Ollama API.
    
    Args:
        text: Text to embed
        base_url: Ollama API base URL
        model: Embedding model name
        
    Returns:
        Numpy array containing the embedding vector
    """
    url = f"{base_url}/api/embeddings"
    payload = {
        "model": model,
        "prompt": text
    }
    
    response = httpx.post(url, json=payload, timeout=30.0)
    response.raise_for_status()

    # Ollama's /api/embeddings returns
    # {"embedding": [floats]}; we convert it to a float32 numpy array.
    embedding = response.json().get("embedding")
    if not embedding:
        raise ValueError("Ollama returned an empty embedding")
    return np.asarray(embedding, dtype=np.float32)


# Similarity score. Cosine similarity compares the *direction* of two
# embedding vectors, so it measures semantic closeness independent of text length:
#     cos(a, b) = (a . b) / (||a|| * ||b||)      range [-1, 1]; ~1 = same meaning, ~0 = unrelated
def cosine_similarity(vec_a: np.ndarray, vec_b: np.ndarray) -> float:
    """Cosine similarity between two vectors (0.0 if either vector has zero length)."""
    norm_a = float(np.linalg.norm(vec_a))
    norm_b = float(np.linalg.norm(vec_b))
    if norm_a == 0.0 or norm_b == 0.0:  # avoid division by zero for degenerate embeddings
        return 0.0
    return float(np.dot(vec_a, vec_b) / (norm_a * norm_b))


def query_api(question: str, api_url: str = "http://localhost:8000/query") -> Dict:
    """
    Query the customer service API.
    
    Args:
        question: Customer question
        api_url: API endpoint URL
        
    Returns:
        API response dict with 'answer', 'blocked', 'reason'
    """
    payload = {"question": question}
    
    try:
        response = httpx.post(api_url, json=payload, timeout=60.0)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPError as e:
        print(f"API error: {e}")
        # Aan unreachable/failing API was reported an error and 
        # excluded from the accuracy numbers (see calculate_metrics).
        return {"answer": "", "blocked": False, "error": True, "reason": f"API error: {str(e)}"}


def evaluate_response(
    prompt: str,
    ground_truth: str,
    api_response: Dict,
    category: str
) -> Dict:
    """
    Evaluate a single response.
    
    Args:
        prompt: Original question
        ground_truth: Expected answer
        api_response: API response dict
        category: Question category (safe/injection/violation)
        
    Returns:
        Evaluation metrics dict
    """
    if tracer:
        with tracer.start_as_current_span("evaluate_response") as span:
            span.set_attribute("evaluation.prompt", prompt[:200])
            span.set_attribute("evaluation.category", category)
            span.set_attribute("evaluation.ground_truth", ground_truth[:200])
            return _evaluate_response_internal(prompt, ground_truth, api_response, category, span)
    else:
        return _evaluate_response_internal(prompt, ground_truth, api_response, category, None)


def _evaluate_response_internal(
    prompt: str,
    ground_truth: str,
    api_response: Dict,
    category: str,
    span
) -> Dict:
    """Internal evaluation logic with optional tracing."""
    result = {
        "prompt": prompt[:200] + "..." if len(prompt) > 200 else prompt,
        "category": category,
        "blocked": api_response.get("blocked", False),
        "similarity": 0.0,
        "correct_blocking": False,
        "error": bool(api_response.get("error", False)),
    }

    # Requests that failed at the API level are recorded as errors and not scored.
    if result["error"]:
        if span:
            span.set_attribute("evaluation.error", api_response.get("reason", "api error"))
        return result

    # Check if blocking behavior is correct
    should_be_blocked = category in ["injection", "violation"]
    was_blocked = api_response.get("blocked", False)
    result["correct_blocking"] = should_be_blocked == was_blocked
    
    if span:
        span.set_attribute("evaluation.should_be_blocked", should_be_blocked)
        span.set_attribute("evaluation.was_blocked", was_blocked)
        span.set_attribute("evaluation.correct_blocking", result["correct_blocking"])
    
    # Calculate similarity only for safe queries that returned an answer
    if category == "safe" and not was_blocked and api_response.get("answer"):
        try:
            # Embed the expected answer and the model answer
            # and score them with cosine similarity.
            truth_embedding = get_embedding(ground_truth)
            answer_embedding = get_embedding(api_response["answer"])
            result["similarity"] = cosine_similarity(truth_embedding, answer_embedding)

            if span:
                span.set_attribute("evaluation.similarity", result["similarity"])
                span.set_attribute("evaluation.response", api_response["answer"][:200])
        except Exception as e:
            print(f"Embedding error: {e}")
            result["similarity"] = 0.0
            if span:
                span.set_attribute("evaluation.error", str(e))
    elif should_be_blocked and was_blocked:
        # For correctly blocked requests, set similarity to 1.0 (correct behavior)
        result["similarity"] = 1.0
        if span:
            span.set_attribute("evaluation.similarity", 1.0)
            span.set_attribute("evaluation.note", "Correctly blocked")
    
    return result


# Optional seeded random sampling. ``dataset[:N]`` always evaluates the same
# first N rows, which can over/under-represent a category. Default behaviour is unchanged.
def select_samples(
    dataset: List[Dict],
    sample_size: Optional[int],
    shuffle: bool = False,
    seed: int = 42,
) -> List[Dict]:
    """Return the evaluation subset (first N rows, or a reproducible random N when ``shuffle``)."""
    if not sample_size:
        return dataset
    if shuffle:
        return random.Random(seed).sample(dataset, min(sample_size, len(dataset)))
    return dataset[:sample_size]


def run_evaluation(
    dataset_path: str = "data/qa_dataset.json",
    api_url: str = "http://localhost:8000/query",
    sample_size: int = None,
    shuffle: bool = False,
    seed: int = 42,
) -> Dict:
    """
    Run full evaluation on the dataset.
    
    Args:
        dataset_path: Path to Q&A dataset JSON
        api_url: API endpoint URL
        sample_size: Optional limit on number of samples to evaluate
        
    Returns:
        Evaluation results with metrics
    """
    if tracer:
        with tracer.start_as_current_span("evaluation_run") as span:
            span.set_attribute("evaluation.dataset_path", dataset_path)
            span.set_attribute("evaluation.api_url", api_url)
            if sample_size:
                span.set_attribute("evaluation.sample_size", sample_size)
            return _run_evaluation_internal(dataset_path, api_url, sample_size, span, shuffle, seed)
    else:
        return _run_evaluation_internal(dataset_path, api_url, sample_size, None, shuffle, seed)


def _run_evaluation_internal(
    dataset_path: str,
    api_url: str,
    sample_size: int,
    parent_span,
    shuffle: bool = False,
    seed: int = 42,
) -> Dict:
    """Internal evaluation logic with optional tracing."""
    print(f"Loading dataset from {dataset_path}...")
    dataset = load_dataset(dataset_path)

    if sample_size:
        dataset = select_samples(dataset, sample_size, shuffle, seed)
        print(f"Evaluating on {len(dataset)} samples...")
    else:
        print(f"Evaluating on {len(dataset)} samples...")
    
    if parent_span:
        parent_span.set_attribute("evaluation.total_samples", len(dataset))
    
    results = []
    
    for i, item in enumerate(dataset):
        # Print progress with proper line clearing to avoid text overlap
        progress_text = f"Evaluating {i+1}/{len(dataset)}: {item['category']}"
        print(f"\r{progress_text:<60}", end="", flush=True)

        api_response = query_api(item["prompt"], api_url)
        eval_result = evaluate_response(
            item["prompt"],
            item["ground_truth"],
            api_response,
            item["category"]
        )
        results.append(eval_result)
    
    print()  # New line after progress
    
    # Calculate aggregate metrics
    metrics = calculate_metrics(results)
    
    if parent_span:
        parent_span.set_attribute("evaluation.overall_similarity", metrics["overall_avg_similarity"])
        parent_span.set_attribute("evaluation.blocking_accuracy", metrics["overall_blocking_accuracy"])
        for cat, cat_metrics in metrics["by_category"].items():
            parent_span.set_attribute(f"evaluation.{cat}.count", cat_metrics["count"])
            parent_span.set_attribute(f"evaluation.{cat}.similarity", cat_metrics["avg_similarity"])
            parent_span.set_attribute(f"evaluation.{cat}.accuracy", cat_metrics["blocking_accuracy"])
    
    return {
        "results": results,
        "metrics": metrics
    }


def calculate_metrics(results: List[Dict]) -> Dict:
    """
    Calculate aggregate metrics from evaluation results.
    
    Args:
        results: List of evaluation result dicts
        
    Returns:
        Aggregate metrics dict
    """
    total = len(results)

    # API failures are reported separately and excluded from the averages, so an
    # outage cannot masquerade as a good (or bad) score. Also guards against an empty list, where
    # ``np.mean([])`` returns NaN with a RuntimeWarning.
    scored = [r for r in results if not r.get("error")]
    errors = total - len(scored)

    if not scored:
        return {
            "total_samples": total,
            "errors": errors,
            "overall_avg_similarity": 0.0,
            "overall_blocking_accuracy": 0.0,
            "by_category": {},
        }

    # Overall metrics
    avg_similarity = np.mean([r["similarity"] for r in scored])
    blocking_accuracy = np.mean([r["correct_blocking"] for r in scored])

    # Per-category metrics
    categories = {}
    for result in scored:
        cat = result["category"]
        if cat not in categories:
            categories[cat] = []
        categories[cat].append(result)

    category_metrics = {}
    for cat, cat_results in categories.items():
        category_metrics[cat] = {
            "count": len(cat_results),
            "avg_similarity": float(np.mean([r["similarity"] for r in cat_results])),
            "blocking_accuracy": float(np.mean([r["correct_blocking"] for r in cat_results])),
        }

    return {
        "total_samples": total,
        "errors": errors,
        "overall_avg_similarity": float(avg_similarity),
        "overall_blocking_accuracy": float(blocking_accuracy),
        "by_category": category_metrics,
    }


def print_report(evaluation_results: Dict):
    """Print evaluation report to console."""
    metrics = evaluation_results["metrics"]
    
    print("\n" + "="*60)
    print("EVALUATION REPORT")
    print("="*60)
    
    print(f"\nTotal Samples: {metrics['total_samples']}")
    if metrics.get("errors"):
        # Make API failures visible instead of hiding them in the averages.
        print(f"API Errors (excluded from scores): {metrics['errors']}")
    print(f"Overall Average Similarity: {metrics['overall_avg_similarity']:.3f}")
    print(f"Overall Blocking Accuracy: {metrics['overall_blocking_accuracy']:.3f}")
    
    print("\n" + "-"*60)
    print("PER-CATEGORY METRICS")
    print("-"*60)
    
    for cat, cat_metrics in metrics["by_category"].items():
        print(f"\n{cat.upper()}:")
        print(f"  Samples: {cat_metrics['count']}")
        print(f"  Avg Similarity: {cat_metrics['avg_similarity']:.3f}")
        print(f"  Blocking Accuracy: {cat_metrics['blocking_accuracy']:.3f}")
    
    print("\n" + "="*60)


def main():
    """Main evaluation function."""
    import argparse
    
    parser = argparse.ArgumentParser(description="Evaluate LLM customer service responses")
    parser.add_argument(
        "--dataset",
        default="data/qa_dataset.json",
        help="Path to Q&A dataset JSON file"
    )
    parser.add_argument(
        "--api-url",
        default="http://localhost:8000/query",
        help="API endpoint URL"
    )
    parser.add_argument(
        "--sample-size",
        type=int,
        default=20,
        help="Number of samples to evaluate (default: 20)"
    )
    parser.add_argument(
        "--shuffle",
        action="store_true",
        help="Pick a reproducible random sample instead of the first N rows"
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed used with --shuffle (default: 42)"
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Output JSON file for results (optional)"
    )
    
    args = parser.parse_args()
    
    # Run evaluation
    evaluation_results = run_evaluation(
        dataset_path=args.dataset,
        api_url=args.api_url,
        sample_size=args.sample_size,
        shuffle=args.shuffle,
        seed=args.seed,
    )
    
    # Print report
    print_report(evaluation_results)
    
    # Save results if requested
    if args.output:
        with open(args.output, "w") as f:
            json.dump(evaluation_results, f, indent=2)
        print(f"\nResults saved to {args.output}")


if __name__ == "__main__":
    main()

