# syntax=docker/dockerfile:1.7
#
# CreaseCheck production image: the React UI and the FastAPI backend in one container on one port.
#
# By default, the image uses the prebuilt IPL data bundle and updates derived tables during the build.
# With the bundle disabled, the entrypoint builds data/unified/ipl.duckdb from Cricsheet (about a
# minute) and trains the models (about 5 minutes) on first start. A volume can retain those files.
#
#   docker build -t creasecheck .
#   docker run -p 8000:8000 -v "$PWD/data:/app/data" creasecheck      # then open http://localhost:8000

# ---------------------------------------------------------------- stage 1: the web UI
FROM node:22-alpine AS web
WORKDIR /app/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# ---------------------------------------------------------------- stage 2: the API, serving the UI
FROM python:3.12-slim AS app

# uv is pinned to the minor version that wrote uv.lock, so a future uv cannot reject or rewrite the lockfile
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH="/app/.venv/bin:$PATH" \
    MALLOC_ARENA_MAX=2 \
    CREASECHECK_DUCKDB_MEM=96MB \
    PORT=8000

WORKDIR /app

# dependencies first, in their own layer, so a code change does not reinstall numpy, scipy and duckdb
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# pyproject.toml names README.md as the package readme, so the project install needs it
COPY README.md LICENSE cli.py ./
COPY pipeline/ pipeline/
COPY models/ models/
COPY api/ api/
COPY data/unified/manifest.json data/unified/manifest.json
RUN uv sync --frozen --no-dev

COPY --from=web /app/web/dist web/dist

# Bake the ~10 MB prebuilt IPL DuckDB + trained models release bundle into the image so Render Free
# Tier (512 MB RAM, no disk) boots in ~3 seconds instead of training for 6 minutes at startup.
# Override or disable with `--build-arg DATA_BUNDLE_URL=""` to build from Cricsheet at first boot.
ARG DATA_BUNDLE_URL="https://github.com/prahallad2005/creasecheck-ipl/releases/download/data-latest/creasecheck-data-bundle.tar.gz"
RUN if [ -n "$DATA_BUNDLE_URL" ]; then \
      python -c "import io, sys, tarfile, urllib.request; \
        url = sys.argv[1]; \
        print('[creasecheck] downloading prebuilt bundle:', url); \
        data = urllib.request.urlopen(url, timeout=60).read(); \
        tarfile.open(fileobj=io.BytesIO(data), mode='r:gz').extractall('/app', filter='data'); \
        print('[creasecheck] unpacked', round(len(data)/1e6, 2), 'MB')" "$DATA_BUNDLE_URL" && \
      if [ ! -f data/models/impact_match_phase.parquet ]; then \
        uv run --no-sync python -m models.impact_model; \
      fi && \
      uv run --no-sync python -m models.ipl_moneyball; \
    fi

# Use the JSON artifacts shipped with this source revision over those in the release bundle.
COPY data/models/*.json data/models/

COPY --chmod=755 <<'EOF' /usr/local/bin/creasecheck-start
#!/bin/sh
# Build whatever the data volume is missing, then serve. CREASECHECK_REBUILD=1 re-downloads Cricsheet and
# retrains, which is how a long-running deployment picks up a new season's matches.
set -eu
cd /app
mkdir -p data/raw data/unified data/models

if [ "${CREASECHECK_REBUILD:-0}" = "1" ]; then
  echo "[creasecheck] CREASECHECK_REBUILD=1: refreshing Cricsheet data and retraining"
  uv run --no-sync python -m pipeline.ingest --force
  uv run --no-sync python -m models.train_all
else
  if [ ! -f data/unified/ipl.duckdb ]; then
    echo "[creasecheck] data/unified/ipl.duckdb not found: building it from Cricsheet (about a minute)"
    uv run --no-sync python -m pipeline.ingest
  fi
  # metrics.json is committed to git, so it says nothing about whether this volume holds trained models
  missing=""
  for f in win_probability.joblib matchup_model.joblib ball_simulator.joblib impact_batting.parquet player_aware_wp.joblib bowler_analytics.parquet ipl_war.parquet season_rosters.json; do
    [ -f "data/models/$f" ] || missing="$missing $f"
  done
  if [ -n "$missing" ]; then
    echo "[creasecheck] training models (missing:$missing), about 5 minutes"
    uv run --no-sync python -m models.train_all
  elif [ ! -f data/models/impact_match_phase.parquet ]; then
    echo "[creasecheck] generating MVP and phase impact tables"
    uv run --no-sync python -m models.impact_model
  fi
fi

echo "[creasecheck] serving on port ${PORT:-8000}"
exec uv run --no-sync uvicorn api.main:app --host 0.0.0.0 --port "${PORT:-8000}" \
  --proxy-headers --forwarded-allow-ips="*"
EOF

EXPOSE 8000

# the first start trains models before the server is up, hence the long start period
HEALTHCHECK --interval=30s --timeout=5s --start-period=15m --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/api/health' % os.environ.get('PORT', '8000'), timeout=4)" || exit 1

CMD ["creasecheck-start"]
