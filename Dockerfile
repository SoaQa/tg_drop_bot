FROM python:3.12-slim-bookworm AS hashwx_native
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev cmake make \
    && rm -rf /var/lib/apt/lists/*
COPY vendor/hashwx /vendor/hashwx
RUN python /vendor/hashwx/verify.py \
    && cmake -S /vendor/hashwx -B /hashwx-native -DCMAKE_BUILD_TYPE=Release \
    && cmake --build /hashwx-native --target hashwx hashwx-tests --parallel 2 \
    && /hashwx-native/hashwx-tests \
    && mkdir -p /out \
    && cp -L /hashwx-native/libhashwx.so /out/libhashwx.so \
    && (gcc --version; cmake --version; ldd --version) > /out/build-info.txt

FROM emscripten/emsdk@sha256:b464d7ebaa6bd9998343abb6d79151d7c4ad3ed652113dccb3d4bd33fe2b8f8d AS hashwx_wasm
COPY vendor/hashwx /vendor/hashwx
RUN python3 /vendor/hashwx/verify.py \
    && emcmake cmake -S /vendor/hashwx -B /hashwx-wasm -DCMAKE_BUILD_TYPE=Release \
    && cmake --build /hashwx-wasm --target hashwx --parallel 2 \
    && "$(em-config BINARYEN_ROOT)/bin/wasm-opt" /hashwx-wasm/hashwx.wasm --mvp-features -o /dev/null

FROM node:22-bookworm-slim AS frontend
WORKDIR /web
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/src.jsx frontend/wind.mjs frontend/beacon.mjs frontend/lasers.mjs frontend/game_runtime.mjs ./
COPY frontend/live_game.mjs frontend/invaders.jsx frontend/invaders_runtime.mjs ./
COPY frontend/local_engine.mjs frontend/local_games.jsx frontend/local_draw.mjs frontend/local_wire.mjs frontend/local_frog_runtime.mjs ./
COPY frontend/game_proof_client.mjs frontend/game_proof_worker.mjs frontend/hashwx_deriver.mjs ./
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
COPY --from=hashwx_wasm /hashwx-wasm/hashwx.wasm /app/src/tg_drop_bot/static/frog/assets/hashwx.wasm
COPY --from=hashwx_wasm /vendor/hashwx/js/hashwx.js /app/src/tg_drop_bot/static/frog/assets/hashwx.js
COPY --from=hashwx_native /out/libhashwx.so /app/src/tg_drop_bot/native/libhashwx.so
COPY --from=hashwx_native /out/build-info.txt /app/src/tg_drop_bot/native/build-info.txt
RUN uv sync --frozen --no-dev

FROM node:22-bookworm-slim AS node_runtime

FROM python:3.12-slim-bookworm

COPY --from=node_runtime /usr/local/bin/node /usr/local/bin/node
RUN apt-get update && apt-get install -y --no-install-recommends libstdc++6 \
    && rm -rf /var/lib/apt/lists/* && node --version

WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1
ARG APP_BUILD_ID=""
ENV APP_BUILD_ID=${APP_BUILD_ID}
LABEL org.opencontainers.image.revision=${APP_BUILD_ID}
LABEL org.opencontainers.image.ref.name="feature/client-games"

COPY --from=builder /app /app
RUN chmod +x /app/docker/entrypoint.sh

ENTRYPOINT ["/app/docker/entrypoint.sh"]
