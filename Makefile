VERSION ?= 0.0.0.dev0
SOURCE_COMMIT ?= $(shell git rev-parse HEAD)
UV ?= build/tools/uv
CANDIDATE_DIR ?= build/candidate
REPORTS_DIR ?= build/security
export PATH := $(abspath build/tools):$(PATH)

.PHONY: ci-setup check-docs check-runtime candidate smoke-candidate security security-verify

ci-setup:
	python3 scripts/install_tools.py uv trivy gitleaks actionlint crane
	$(UV) sync --locked --extra prod

check-docs:
	$(UV) run --locked pre-commit run --all-files
	$(UV) run --locked mkdocs build --strict
	build/tools/actionlint
	python3 -c 'from pathlib import Path; assert all(Path(p).is_file() for p in ("README.md", "LICENSE", "SECURITY.md", "CONTRIBUTING.md"))'
	$(UV) run --locked python -c 'from scripts.security import ROOT, check_external_components; check_external_components(ROOT)'
	git diff --check

check-runtime:
	$(UV) run --locked ruff check .
	$(UV) run --locked ruff format --check .
	$(UV) run --locked mypy .
	docker build --pull --no-cache-filter api-test --target api-test .
	docker build --pull --no-cache-filter ui-test --target ui-test .

candidate:
	docker build --pull --no-cache-filter runtime-base --build-arg VERSION=$(VERSION) --label org.opencontainers.image.revision=$(SOURCE_COMMIT) -t test-workspace-r:candidate .
	docker build --pull --no-cache-filter api-base,api-test-deps,api-test --target api-test --build-arg VERSION=$(VERSION) -t test-workspace-r:api-checks .
	docker build --pull --no-cache-filter ui-deps,ui-source,ui-test --target ui-test -t test-workspace-r:ui-checks .
	$(UV) run --locked python -m scripts.security prepare --candidate $(CANDIDATE_DIR) --version $(VERSION) --commit $(SOURCE_COMMIT) $(CANDIDATE_FLAGS)

smoke-candidate:
	$(UV) run --locked python -m scripts.security smoke --candidate $(CANDIDATE_DIR)

security:
	$(UV) run --locked python -m scripts.security scan --candidate $(CANDIDATE_DIR) --reports $(REPORTS_DIR)

security-verify:
	$(UV) run --locked python -m scripts.security verify --candidate $(CANDIDATE_DIR) --reports $(REPORTS_DIR) --version $(VERSION) --commit $(SOURCE_COMMIT)
