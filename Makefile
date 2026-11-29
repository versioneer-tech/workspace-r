VERSION ?= 0.0.0.dev0
SOURCE_COMMIT ?= $(shell git rev-parse HEAD)
UV ?= build/tools/uv
export PATH := $(abspath build/tools):$(PATH)

.PHONY: ci-setup check-docs check-runtime candidate smoke-candidate security security-verify

ci-setup:
	python3 scripts/install_tools.py uv trivy gitleaks actionlint crane
	$(UV) lock --check
	$(UV) sync --frozen --extra dev --extra prod

check-docs:
	$(UV) run --no-sync pre-commit run --all-files
	build/tools/actionlint
	python3 -c 'from pathlib import Path; assert all(Path(p).is_file() for p in ("README.md", "LICENSE", "SECURITY.md", "CONTRIBUTING.md"))'
	python3 -c 'from scripts.security import ROOT, check_external_components; check_external_components(ROOT)'
	git diff --check

check-runtime:
	$(UV) run --no-sync ruff check .
	$(UV) run --no-sync ruff format --check .
	$(UV) run --no-sync mypy .
	docker build --pull --no-cache-filter api-test --target api-test .
	docker build --pull --no-cache-filter ui-test --target ui-test .

candidate:
	docker build --pull --no-cache-filter runtime-base --build-arg VERSION=$(VERSION) --label org.opencontainers.image.revision=$(SOURCE_COMMIT) -t test-workspace-api:candidate .
	docker build --pull --no-cache-filter api-test --target api-test --build-arg VERSION=$(VERSION) -t test-workspace-api:api-checks .
	docker build --pull --no-cache-filter ui-test --target ui-test -t test-workspace-api:ui-checks .
	$(UV) run --no-sync python -m scripts.security prepare --version $(VERSION) --commit $(SOURCE_COMMIT) $(CANDIDATE_FLAGS)

smoke-candidate:
	$(UV) run --no-sync python -m scripts.security smoke

security:
	$(UV) run --no-sync python -m scripts.security scan

security-verify:
	$(UV) run --no-sync python -m scripts.security verify --version $(VERSION) --commit $(SOURCE_COMMIT)
