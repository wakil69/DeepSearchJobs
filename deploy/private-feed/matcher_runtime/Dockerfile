# Build with matcher_runtime/prepare-worker-context (clean pinned upstream source).
FROM docker.io/library/python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3
WORKDIR /srv/matcher
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DATA_DIR=/data LOG_LEVEL=ERROR LLM_PROVIDER=ollama
COPY requirements-aarch64.txt ./
RUN python -m pip install --no-cache-dir --require-hashes --only-binary=:all: -r requirements-aarch64.txt \
    && mkdir -p /data && chown 65532:65532 /data && chmod 0700 /data
COPY --chmod=0555 app ./app
USER 65532:65532
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log", "--no-proxy-headers", "--limit-concurrency", "4"]
