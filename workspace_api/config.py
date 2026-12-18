# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

import os
import re

PREFIX_FOR_NAME = os.environ.get("PREFIX_FOR_NAME", "")
DISABLE_STORAGE = os.environ.get("DISABLE_STORAGE", "false")
DISABLE_DATALAB = os.environ.get("DISABLE_DATALAB", "false")
USE_VCLUSTER = os.environ.get("USE_VCLUSTER", "false")
UI_MODE = os.environ.get("UI_MODE", "no")
FRONTEND_URL = os.environ.get("FRONTEND_URL", "/ui/management")
AUTH_MODE = os.environ.get("AUTH_MODE", "gateway")
GATEWAY_LOGOUT_URL = os.environ.get("GATEWAY_LOGOUT_URL", "")
AUTH_AUDIENCE = os.environ.get("AUTH_AUDIENCE", "workspace-api")
AUTH_DEBUG = os.environ.get("AUTH_DEBUG", "false").strip().lower() in {"1", "true", "yes", "on"}
OAUTH_TIMEOUT_SECONDS = os.environ.get("OAUTH_TIMEOUT_SECONDS", "10")
STORES = os.environ.get("STORES", "postgres,valkey")
