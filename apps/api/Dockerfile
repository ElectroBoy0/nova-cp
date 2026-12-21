# =============================================================
# NovaCP API — Dockerfile
# Multi-stage build: development + production
# =============================================================

# ---- Base stage ----
FROM python:3.12-slim AS base

# Security: run as non-root user
RUN groupadd --gid 1001 novacp \
    && useradd --uid 1001 --gid novacp --shell /bin/bash --create-home novacp

# Install system deps required by asyncpg, C++ compiler (g++ for sandboxed C++ execution), and Java
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    g++ \
    default-jdk-headless \
    && rm -rf /var/lib/apt/lists/*

# Precompile <bits/stdc++.h> for C++20 (-O2 -DONLINE_JUDGE) so sandboxed C++
# compilations complete rapidly even on CPU/RAM-constrained containers
RUN set -eux; \
    STDCXX_HEADER="$(echo '#include <bits/stdc++.h>' | g++ -std=c++20 -M -x c++ - | tr ' \t' '\n' | grep -m1 '/bits/stdc++.h$' || true)"; \
    if [ -z "$STDCXX_HEADER" ]; then \
        STDCXX_HEADER="$(find /usr/include -path '*/bits/stdc++.h' -print -quit || true)"; \
    fi; \
    if [ -n "$STDCXX_HEADER" ] && [ -f "$STDCXX_HEADER" ]; then \
        g++ -O2 -std=c++20 -DONLINE_JUDGE -x c++-header "$STDCXX_HEADER" -o "${STDCXX_HEADER}.gch"; \
        chmod 644 "${STDCXX_HEADER}.gch"; \
    fi

# Install uv — the fast Python package manager
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

# ---- Development stage ----
FROM base AS development

# Copy dependency files first (layer cache)
COPY pyproject.toml uv.lock* .python-version ./

# Install ALL deps including dev (--all-extras)
RUN uv sync --all-extras --no-install-project

# Copy source code
COPY . .

# Install the project itself
RUN uv sync --all-extras

# Switch to non-root user
USER novacp

EXPOSE 8000

# Hot-reload in development (exclude .venv to avoid reload loop)
CMD ["uv", "run", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload", "--reload-exclude", ".venv"]

# ---- Production stage ----
FROM base AS production

# Copy dependency files
COPY pyproject.toml uv.lock* .python-version ./

# Install only production deps
RUN uv sync --no-dev --no-install-project

# Copy source
COPY . .

# Install project
RUN uv sync --no-dev

# Fix permissions for non-root user
RUN chown -R novacp:novacp /app

# Switch to non-root user
USER novacp

ENV PORT=8000
EXPOSE 8000 8080

# Production: dynamically bind to assigned $PORT (Render / Railway / Cloud)
CMD ["sh", "-c", "uv run uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers ${WEB_CONCURRENCY:-1} --log-level info"]
