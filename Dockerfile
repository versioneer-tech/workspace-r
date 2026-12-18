ARG VERSION=0.0.0+local

FROM python:3.12.16-alpine3.23@sha256:9a7b46da82fe49a9118e0aa7e35ac3b831aa53ad4f4ebf3e16654732bc958a62 AS api-base

COPY --from=ghcr.io/astral-sh/uv:0.13.16@sha256:492bbd8e3e2c99944a4c1d7b27710e89394d969552b744997797029223094c09 /uv /usr/local/bin/uv

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv

RUN apk upgrade --no-cache \
 && python -m pip uninstall --yes pip

WORKDIR /api
COPY pyproject.toml uv.lock README.md ./

FROM api-base AS api-deps
RUN uv sync --locked --no-default-groups --extra prod --no-install-project --no-cache

FROM api-deps AS api-builder
COPY workspace_api/ ./workspace_api
ARG VERSION
RUN SETUPTOOLS_SCM_PRETEND_VERSION_FOR_WORKSPACE_R="$VERSION" \
    uv sync --locked --no-default-groups --extra prod --no-editable --no-cache

FROM api-base AS api-test-deps
RUN uv sync --locked --extra prod --no-install-project --no-cache

FROM api-test-deps AS api-test
COPY workspace_api/ workspace_api/
COPY scripts/ scripts/
COPY .github/workflows/ .github/workflows/
COPY docs/CNAME docs/CNAME
COPY docs/imgs/ docs/imgs/
COPY mkdocs.yml ./
COPY workspace_ui/luigi-shell/ workspace_ui/luigi-shell/
COPY workspace_ui/management/package-lock.json workspace_ui/management/
ARG VERSION
RUN SETUPTOOLS_SCM_PRETEND_VERSION_FOR_WORKSPACE_R="$VERSION" \
    uv sync --locked --extra prod --no-editable --no-cache \
 && KUBECONFIG=/tmp/no-cluster-config uv run --no-sync pytest workspace_api/tests

FROM node:22.24.0-alpine3.24@sha256:c61d3350ca158f233d0089b94230c2225bbad04cf25d7c7b9f7dd1a113ff8a75 AS ui-deps
ADD --checksum=sha256:ee5fc68e724c4bdba38db9d96d9c661d4e736e4be7001ae44d2fbbaa52159514 https://registry.npmjs.org/npm/-/npm-11.21.3.tgz /tmp/npm.tgz
RUN apk upgrade --no-cache \
 && npm install --global --ignore-scripts /tmp/npm.tgz \
 && rm /tmp/npm.tgz

FROM ui-deps AS ui-install
WORKDIR /ui/management
COPY workspace_ui/management/package.json workspace_ui/management/package-lock.json ./
RUN npm ci --ignore-scripts

FROM ui-install AS ui-source
COPY workspace_ui/management ./
# Run install scripts after the Quasar configuration is available.
RUN --network=none npm rebuild

FROM ui-source AS ui-test
RUN apk add --no-cache bash rsync python3
COPY workspace_ui/luigi-shell /ui/luigi-shell
COPY workspace_ui/build_dist.sh /ui/build_dist.sh
RUN npm test && npm run lint

FROM ui-source AS ui-builder
RUN npm run build && test -f dist/index.html
COPY workspace_ui/luigi-shell /ui/luigi-shell
RUN test -f /ui/luigi-shell/landing.html && test -f /ui/luigi-shell/ui.html

FROM scratch AS ui-dist
COPY --from=ui-builder /ui/luigi-shell/ /
COPY --from=ui-builder /ui/management/dist/ /management/

FROM python:3.12.16-alpine3.23@sha256:9a7b46da82fe49a9118e0aa7e35ac3b831aa53ad4f4ebf3e16654732bc958a62 AS runtime-base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    prometheus_multiproc_dir=/var/tmp/prometheus_multiproc_dir \
    UI_DIST_DIR=/home/app/static \
    PATH=/opt/venv/bin:$PATH

RUN apk upgrade --no-cache \
 && apk add --no-cache ca-certificates mailcap \
 && python -m pip uninstall --yes pip \
 && mkdir -p "$prometheus_multiproc_dir" "$UI_DIST_DIR"

RUN addgroup -g 1000 app && adduser -D -h /home/app -s /bin/sh -u 1000 -G app app

FROM runtime-base AS runtime
ARG VERSION
LABEL version=${VERSION}

COPY --from=api-builder /opt/venv /opt/venv

COPY --from=ui-dist --chown=app:app / ${UI_DIST_DIR}/
COPY workspace_ui/management/package.json workspace_ui/management/package-lock.json /usr/share/workspace-r/frontend/
COPY scripts/external/ /usr/share/workspace-r/external/

COPY resources/gunicorn.conf.py /etc/gunicorn.conf.py

RUN chown -R app:app /var/tmp/prometheus_multiproc_dir
USER 1000:1000
WORKDIR /home/app

EXPOSE 8181
CMD ["gunicorn", "--config", "/etc/gunicorn.conf.py"]
