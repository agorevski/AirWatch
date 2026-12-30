PYTHON ?= python
PIP ?= $(PYTHON) -m pip
COMPOSE ?= docker compose
CONFIG ?= config.example.yaml

.PHONY: install test lint artifact run-local simulate up down logs psql

install:
	$(PIP) install --upgrade pip
	$(PIP) install -e ".[dev,maps]"

test:
	$(PYTHON) -m pytest tests scripts/test_map_ops.py

lint:
	$(PYTHON) -m ruff check .
	$(PYTHON) -m mypy airwatch

artifact:
	$(PYTHON) scripts/verify_artifact.py

# Pure local simulation: mock provider + console notifier + in-memory store.
# This does not require Docker, Postgres, Redis, or Discord.
run-local:
	$(PYTHON) -m airwatch simulate --config "$(CONFIG)"

simulate: run-local

up:
	$(COMPOSE) up --build -d

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f backend

psql:
	$(COMPOSE) exec postgres psql -U "$${POSTGRES_USER:-airwatch}" -d "$${POSTGRES_DB:-airwatch}"
