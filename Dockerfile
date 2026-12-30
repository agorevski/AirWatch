# syntax=docker/dockerfile:1

FROM python:3.13-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_ROOT_USER_ACTION=ignore \
    MPLCONFIGDIR=/app/.cache/matplotlib

FROM base AS builder

WORKDIR /build
COPY pyproject.toml README.md ./

# Export the dependency list on its own so that source and unrelated metadata
# changes keep the runtime dependency layer cached.
RUN python -c 'import tomllib; p = tomllib.load(open("pyproject.toml", "rb"))["project"]; print(*p["dependencies"], *p["optional-dependencies"]["maps"], sep="\n")' > /requirements.txt

COPY airwatch ./airwatch
RUN python -m pip wheel --no-deps --wheel-dir /wheels .

FROM base AS runtime

RUN groupadd --system airwatch \
    && useradd --system --gid airwatch --home-dir /app --create-home airwatch

WORKDIR /app

# rasterio's wheel bundles GDAL, GEOS and PROJ but expects the system libexpat.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libexpat1 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /requirements.txt /requirements.txt
RUN python -m pip install --only-binary=:all: -r /requirements.txt

RUN mkdir -p /app/snapshots /app/.cache/matplotlib \
    && chown -R airwatch:airwatch /app

RUN --mount=type=bind,from=builder,source=/wheels,target=/wheels \
    python -m pip install --no-deps --no-index /wheels/*.whl

USER airwatch
EXPOSE 8000

CMD ["python", "-m", "airwatch", "run", "--config", "/app/config.yaml"]
