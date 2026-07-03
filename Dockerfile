# syntax=docker/dockerfile:1

FROM python:3.13-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    MPLCONFIGDIR=/app/.cache/matplotlib

# Runtime geospatial/native libraries used by matplotlib and optional map rendering.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        gdal-bin \
        libgdal-dev \
        libgeos-dev \
        libproj-dev \
        proj-bin \
        proj-data \
    && rm -rf /var/lib/apt/lists/*

FROM base AS builder

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        gcc \
        pkg-config \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build
COPY . .

# pyproject.toml declares README.md as project metadata; keep image builds robust
# when the repository checkout does not include one.
RUN test -f README.md || printf '# AirWatch\n' > README.md

RUN python -m pip install --upgrade pip setuptools wheel \
    && python -m pip wheel --wheel-dir /wheels ".[maps]"

FROM base AS runtime

RUN groupadd --system airwatch \
    && useradd --system --gid airwatch --home-dir /app --create-home airwatch

WORKDIR /app

COPY --from=builder /wheels /wheels
RUN python -m pip install --no-index --find-links=/wheels "airwatch[maps]" \
    && rm -rf /wheels

COPY --chown=airwatch:airwatch . .
RUN mkdir -p /app/snapshots /app/.cache/matplotlib \
    && chown -R airwatch:airwatch /app

USER airwatch
EXPOSE 8000

CMD ["python", "-m", "airwatch", "run", "--config", "/app/config.yaml"]
