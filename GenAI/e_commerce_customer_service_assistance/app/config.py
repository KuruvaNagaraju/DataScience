"""Configuration settings for the customer service application."""

import os
from dotenv import load_dotenv

load_dotenv()  # read .env if it exists; variables already set in the environment take precedence


# Small typed helpers so a bad env value (e.g. APP_PORT="abc") fails fast with a
# clear message instead of a bare ValueError deep in the import chain.
def _get_int(name: str, default: int) -> int:
    raw = os.getenv(name, str(default))
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be an integer, got {raw!r}") from exc


def _get_float(name: str, default: float) -> float:
    raw = os.getenv(name, str(default))
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be a number, got {raw!r}") from exc


def _get_bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


# Ollama API settings
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
LLM_MODEL = os.getenv("LLM_MODEL", "smollm2:135m")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "nomic-embed-text")

# Application settings
APP_HOST = os.getenv("APP_HOST", "0.0.0.0")
APP_PORT = _get_int("APP_PORT", 8000)

# Phoenix observability settings
PHOENIX_ENDPOINT = os.getenv("PHOENIX_ENDPOINT", "http://localhost:6006")
PHOENIX_ENABLED = _get_bool("PHOENIX_ENABLED", False)
PHOENIX_API_KEY = os.getenv("PHOENIX_API_KEY", "")  # only needed if Phoenix has auth enabled / Phoenix Cloud

# LLM param values are configurable so they can be tuned per environment without a code change or rebuild.
MAX_INPUT_LENGTH = _get_int("MAX_INPUT_LENGTH", 1000)  # max characters accepted from a customer
LLM_TEMPERATURE = _get_float("LLM_TEMPERATURE", 0.2)  # low = more deterministic support answers
LLM_MAX_TOKENS = _get_int("LLM_MAX_TOKENS", 200)  # cap on generated tokens (cost + latency)
LLM_TIMEOUT_SECONDS = _get_float("LLM_TIMEOUT_SECONDS", 60.0)  # per-request LLM time budget
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

# System prompt for the customer service LLM
SYSTEM_PROMPT = """You are a helpful customer service assistant for an e-commerce retail company. 
You assist customers with:
- Order status and tracking
- Shipping and delivery questions
- Returns and refunds
- Product information
- Account management

Provide clear, concise, and helpful responses. If you cannot help with a request, 
politely explain why."""
