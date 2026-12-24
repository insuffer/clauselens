# ClauseLens workbench image: React frontend + FastAPI backend, single container.
# Build:  docker build -t clauselens .
# Run:    docker compose up --build   (see docker-compose.yml)
# Note: demo auth defaults ON (seeded demo account only). For any non-demo
# deployment set CLAUSELENS_DEMO_AUTH=0.

FROM node:22-alpine AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.12-slim AS app
ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    CLAUSELENS_DATA_DIR=/app/data \
    HENGQI_WEB_DIST=/app/web/dist
WORKDIR /app

COPY pyproject.toml README.md ./
COPY src/ ./src/
# Editable install: runtime assets (playbooks/configs/samples) are resolved
# relative to the source tree (ROOT_DIR), so the package must stay in /app/src
# instead of site-packages, or startup cannot find the playbook.
RUN pip install --no-cache-dir -e .

# Runtime assets resolved relative to the repo root (ROOT_DIR).
COPY configs/ ./configs/
COPY playbooks/ ./playbooks/
COPY schemas/ ./schemas/
COPY samples/ ./samples/
COPY --from=web /web/dist ./web/dist

RUN useradd --create-home --uid 10001 clauselens \
    && mkdir -p /app/data \
    && chown -R clauselens:clauselens /app/data
USER clauselens

VOLUME ["/app/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"

CMD ["clauselens", "serve", "--host", "0.0.0.0", "--port", "8000"]
