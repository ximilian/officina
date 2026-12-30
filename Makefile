.DEFAULT_GOAL := help
UV ?= uv
RUN := $(UV) run --all-packages
PACKAGES := pacta faber magister
SRC := $(foreach p,$(PACKAGES),packages/$(p)/src packages/$(p)/tests)

# Each package's `tests/` is its own `tests` package, so every package runs
# in a separate pytest process.
define pytest_each
	@set -e; for p in $(PACKAGES); do \
		echo "== $$p"; \
		$(RUN) python -m pytest packages/$$p/tests -n auto $(1); \
	done
endef

.PHONY: help install test test-fast cov lint typecheck bandit zizmor format format-check format-fix schema build check clean

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "} {printf "  %-14s %s\n", $$1, $$2}'

install: ## Sync every package and the dev group
	$(UV) sync --all-packages

test: ## Run every package's full test suite
	$(call pytest_each,)

test-fast: ## Run the tests, skipping those that need Go or a JDK
	$(call pytest_each,-m "not go and not kotlin")

cov: ## Run the tests with a branch coverage report
	$(call pytest_each,--cov --cov-report=term-missing)

lint: ## Run ruff lint checks
	$(RUN) ruff check $(SRC)

typecheck: ## Run pyright (standard mode) on every package's src
	$(RUN) pyright

bandit: ## Run the bandit security scan on every package's src
	$(RUN) bandit -c pyproject.toml -r $(foreach p,$(PACKAGES),packages/$(p)/src)

zizmor: ## Audit GitHub workflows with zizmor
	uvx zizmor --config .github/zizmor.yml .github/workflows

format: ## Format code with ruff
	$(RUN) ruff format $(SRC)

format-check: ## Verify formatting without changing files
	$(RUN) ruff format --check $(SRC)

format-fix: ## Apply ruff autofixes and format
	$(RUN) ruff check --fix $(SRC)
	$(RUN) ruff format $(SRC)

schema: ## Re-export packages/pacta/{schema,fixtures} from the Pacta models
	$(RUN) magister schema export packages/pacta

build: ## Build the wheels and sdists of every package into dist/
	$(UV) build --all-packages

check: lint typecheck format-check test ## Lint, typecheck, format check and tests

clean: ## Remove caches and build artifacts
	rm -rf .pytest_cache .ruff_cache .coverage htmlcov dist
	find . -type d -name __pycache__ -not -path './.venv/*' -prune -exec rm -rf {} +
