# Dockerfile for the customer service application

FROM python:3.11-slim

# PYTHONDONTWRITEBYTECODE avoids stray .pyc files and PIP_NO_CACHE_DIR keeps the image smaller.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    OLLAMA_BASE_URL=http://ollama:11434

# Set working directory
WORKDIR /app

# Install uv for dependency management
RUN pip install uv

# Copy dependency files
COPY pyproject.toml ./

# Install dependencies using uv
RUN uv pip install --system -r pyproject.toml

# Copy application code
# Tests are not shipped in the runtime image (they run in CI / locally).
COPY app/ ./app/
COPY data/ ./data/
COPY evaluation/ ./evaluation/

# Run as an unprivileged user. If the app is ever compromised (e.g. via a successful
# prompt injection reaching a tool), the attacker does not get root inside the container.
RUN useradd --create-home --uid 10001 appuser && chown -R appuser:appuser /app
USER appuser

# Expose the application port
EXPOSE 8000

# Container-level health check against the liveness endpoint (no extra tools needed).
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health', timeout=3)" || exit 1

# Run the application
# --proxy-headers: trust X-Forwarded-* from the load balancer / ingress in front of the container.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
