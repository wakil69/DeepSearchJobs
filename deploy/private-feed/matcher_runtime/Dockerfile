# Build with matcher_runtime/prepare-worker-context (clean pinned upstream source).
# Glibc-compatible distribution: preserve CPython 3.13 manylinux wheel ABI.
# Install locked wheels in a separate stage; do not ship the installer or setuptools.
FROM cgr.dev/chainguard/wolfi-base@sha256:25de3aff4a3a36db9cf0e52d596d07240e7b50a2ea62c33b2f85af00ef34ef48 AS base
RUN apk upgrade --no-cache && apk add --no-cache \
      python-3.13=3.13.18_git20261215-r0 \
      sqlite-libs=3.55.0-r0 ca-certificates=20261118-r0 libstdc++=16.2.0-r5

FROM base AS wheels
RUN apk add --no-cache py3.13-pip=26.3.1-r0
WORKDIR /build
COPY requirements-aarch64.txt ./
RUN python -m pip install --no-cache-dir --require-hashes --only-binary=:all: \
      --target /opt/matcher-deps -r requirements-aarch64.txt \
    && PYTHONPATH=/opt/matcher-deps python -m pip check

FROM base AS runtime
COPY --from=wheels /opt/matcher-deps /opt/matcher-deps
WORKDIR /srv/matcher
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DATA_DIR=/data LOG_LEVEL=ERROR LLM_PROVIDER=ollama PYTHONPATH=/opt/matcher-deps
RUN mkdir -p /data && chown 65532:65532 /data && chmod 0700 /data \
    && python -c 'import importlib.util, ssl; assert importlib.util.find_spec("pip") is None; assert importlib.util.find_spec("setuptools") is None; assert ssl.create_default_context().cert_store_stats()["x509_ca"] > 0; import onnxruntime, numpy, lxml, cryptography, urllib3; assert urllib3.__version__ == "2.8.0"'
COPY --chmod=0555 app ./app
USER 65532:65532
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log", "--no-proxy-headers", "--limit-concurrency", "4"]
