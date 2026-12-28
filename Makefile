# CanonGraph — common dev tasks. Run `make help` for the list.
# Prefers the project venv if present, else system python3.
PYTHON ?= $(shell [ -x .venv/bin/python ] && echo .venv/bin/python || echo python3)

.DEFAULT_GOAL := help

.PHONY: help test seed token release-gate release-gate-quick

help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-8s\033[0m %s\n", $$1, $$2}'

test:  ## Run the test suite
	$(PYTHON) -m pytest -q

seed:  ## Load synthetic demo data into the graph (reads .env if present)
	@set -a; [ -f .env ] && . ./.env; set +a; \
	PYTHONPATH=. $(PYTHON) scripts/seed_demo.py

token:  ## Generate a random CG_AUTH_TOKEN
	@$(PYTHON) -c "import secrets; print(secrets.token_urlsafe(32))"

release-gate:  ## The release gate: every stage, report in release-report/ (ARGS="--llm" etc.)
	$(PYTHON) scripts/release_gate.py $(ARGS)

release-gate-quick:  ## The release gate's fast subset (~10 min)
	$(PYTHON) scripts/release_gate.py --quick $(ARGS)
