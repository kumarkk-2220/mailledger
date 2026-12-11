# Multi-arch (amd64 / arm64 - Oracle Ampere A1) image used by both the api and worker services.
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    MAILLEDGER_CONFIG_DIR=/app/config FASTEMBED_CACHE_PATH=/data/models
WORKDIR /app/backend

COPY backend/pyproject.toml ./
# install only the dependency list (the app runs from source, no package build needed)
RUN python -c "import tomllib; p = tomllib.load(open('pyproject.toml', 'rb'))['project']; print('\n'.join(p['dependencies'] + p['optional-dependencies']['embeddings']))" > /tmp/requirements.txt  && pip install --upgrade pip && pip install -r /tmp/requirements.txt

COPY backend/ ./
COPY config/ /app/config/
RUN useradd --system --uid 10001 --home /app app && mkdir -p /data/models && chown -R app /data /app
USER app

COPY --chmod=755 backend/docker-entrypoint.sh /usr/local/bin/entrypoint
ENTRYPOINT ["entrypoint"]
CMD ["api"]
