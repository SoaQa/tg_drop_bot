FROM node:22-bookworm-slim AS frontend
WORKDIR /web
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/src.jsx frontend/wind.mjs frontend/beacon.mjs frontend/lasers.mjs frontend/game_runtime.mjs ./
COPY frontend/live_game.mjs frontend/invaders.jsx frontend/invaders_runtime.mjs ./
COPY frontend/local_engine.mjs frontend/local_games.jsx frontend/local_draw.mjs frontend/local_wire.mjs ./
COPY frontend/game_proof_client.mjs frontend/game_proof_worker.mjs ./
RUN npm run build

FROM ghcr.io/astral-sh/uv:0.6.1-python3.12-bookworm AS builder

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1
ENV UV_LINK_MODE=copy

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY . .
COPY --from=frontend /src/tg_drop_bot/static/frog/assets/app.js /app/src/tg_drop_bot/static/frog/assets/app.js
COPY --from=frontend /src/tg_drop_bot/static/frog/assets/proof-worker.js /app/src/tg_drop_bot/static/frog/assets/proof-worker.js
RUN uv sync --frozen --no-dev

FROM node:22-bookworm-slim AS node_runtime

FROM python:3.12-slim

COPY --from=node_runtime /usr/local/bin/node /usr/local/bin/node
RUN apt-get update && apt-get install -y --no-install-recommends libstdc++6 \
    && rm -rf /var/lib/apt/lists/* && node --version

WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1

COPY --from=builder /app /app
RUN chmod +x /app/docker/entrypoint.sh

ENTRYPOINT ["/app/docker/entrypoint.sh"]
