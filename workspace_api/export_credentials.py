# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

# ruff: noqa: T201

"""Supply AWS CLI credentials for Datalab exports."""

import base64
import fcntl
import hashlib
import json
import math
import os
import re
import secrets
import stat
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Any, TextIO

settings: dict[str, Any] = {}


class CommandError(Exception):
    pass


class OAuthError(CommandError):
    def __init__(self, code: str) -> None:
        super().__init__("The identity provider rejected the request. Check the client, export scope, and login.")
        self.code = code


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


opener = urllib.request.build_opener(NoRedirect())


def request_json(url: str, form: dict[str, str] | None = None) -> dict[str, Any]:
    target = urllib.parse.urlsplit(url)
    if (
        target.scheme != "https"
        or not target.netloc
        or target.netloc != urllib.parse.urlsplit(settings["issuer"]).netloc
        or target.username
        or target.password
        or any(ord(char) < 33 for char in url)
    ):
        msg = "The identity endpoint must use HTTPS on the issuer's host."
        raise CommandError(msg)
    data = urllib.parse.urlencode(form).encode() if form is not None else None
    # The issuer host is checked above and the opener rejects redirects.
    request = urllib.request.Request(url, data=data, headers={"Accept": "application/json"})  # noqa: S310
    try:
        with opener.open(request, timeout=20) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        try:
            code = json.load(error).get("error", "")
        except (ValueError, AttributeError):
            code = ""
        raise OAuthError(code) from None


def discover() -> dict[str, Any]:
    issuer = settings["issuer"].rstrip("/")
    discovery = request_json(issuer + "/.well-known/openid-configuration")
    if discovery.get("issuer", "").rstrip("/") != issuer:
        msg = "Identity discovery returned a different issuer."
        raise CommandError(msg)
    return discovery


@contextmanager
def login_terminal() -> Iterator[TextIO]:
    # AWS captures the credential process output, so interaction uses its terminal directly.
    with ExitStack() as stack:
        try:
            terminal = stack.enter_context(open("/dev/tty", "w", encoding="utf-8"))
        except OSError:
            msg = "Device login needs a terminal. Run AWS CLI interactively or select client-credentials or token mode."
            raise CommandError(msg) from None
        yield terminal


def device_login(discovery: dict[str, Any], client: dict[str, str], scope: str, terminal: TextIO) -> dict[str, Any]:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
    device = request_json(
        discovery["device_authorization_endpoint"],
        {**client, "scope": scope, "code_challenge": challenge, "code_challenge_method": "S256"},
    )
    lifetime = float(device["expires_in"])
    interval = float(device.get("interval", 5))
    if not math.isfinite(lifetime) or lifetime <= 0 or not math.isfinite(interval) or interval < 0:
        msg = "Invalid device login timing."
        raise CommandError(msg)
    print("Open " + device["verification_uri"] + " and enter code " + device["user_code"], file=terminal, flush=True)
    deadline = time.monotonic() + min(lifetime, 900)
    interval = max(1, interval)
    while time.monotonic() + interval < deadline:
        time.sleep(interval)
        try:
            return request_json(
                discovery["token_endpoint"],
                {
                    **client,
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                    "device_code": device["device_code"],
                    "code_verifier": verifier,
                },
            )
        except OAuthError as error:
            if error.code == "slow_down":
                interval += 5
            elif error.code != "authorization_pending":
                msg = "Browser login was denied or expired."
                raise CommandError(msg) from None
    msg = "Browser login timed out. Run the AWS command again."
    raise CommandError(msg)


def token_expiry(token: str, workspace: str, export: str, *, shared: bool) -> float:
    # The S3 service verifies the JWT signature. These checks control local use.
    part = token.split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    roles = claims.get("resource_access", {}).get(workspace, {}).get("roles", [])
    role = "s3_" + export
    audiences = claims.get("aud", [])
    audiences = [audiences] if isinstance(audiences, str) else audiences
    expires = float(claims["exp"])
    if (
        workspace not in audiences
        or claims.get("iss", "").rstrip("/") != settings["issuer"].rstrip("/")
        or not math.isfinite(expires)
        or expires <= time.time()
    ):
        msg = "The token is expired or has the wrong issuer or workspace audience."
        raise CommandError(msg)
    if not isinstance(roles, list) or role not in roles:
        msg = "The signed-in account does not have the selected export role."
        raise CommandError(msg)
    if any(not isinstance(grant, str) or not grant.startswith("s3_") for grant in roles) or (not shared and set(roles) != {role}):
        msg = "The token contains extra workspace permissions. Request only the required export scopes."
        raise CommandError(msg)
    return expires


def cache_path() -> Path:
    if override := os.environ.get("DATALAB_S3_CACHE_DIR"):
        return Path(override).expanduser()
    if parent := os.environ.get("DATALAB_TOKEN_CACHE_DIR"):
        return Path(parent).expanduser() / "s3"
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "datalab" / "s3"


@contextmanager
def cache_directory(path: Path) -> Iterator[int]:
    # Open each component without following symlinks, including after a rename.
    path = path.absolute()
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(path.anchor, flags)
    try:
        for part in path.parts[1:]:
            with suppress(FileExistsError):
                os.mkdir(part, 0o700, dir_fd=directory)
            child = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        info = os.fstat(directory)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            msg = "The S3 cache directory must be owned by the current user with mode 0700."
            raise CommandError(msg)
        yield directory
    finally:
        os.close(directory)


def cache_file(directory: int, name: str, flags: int) -> int:
    descriptor = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=directory)
    info = os.fstat(descriptor)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1:
        os.close(descriptor)
        msg = "S3 cache files must be private regular files owned by the current user."
        raise CommandError(msg)
    return descriptor


@contextmanager
def cache_lock(directory: int, name: str) -> Iterator[None]:
    with os.fdopen(cache_file(directory, name + ".lock", os.O_RDWR | os.O_CREAT), "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def read_cache(directory: int, name: str) -> dict[str, Any]:
    try:
        with os.fdopen(cache_file(directory, name, os.O_RDONLY)) as source:
            value = json.load(source)
    except (FileNotFoundError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def save_cache(directory: int, name: str, value: dict[str, Any]) -> None:
    temporary = "." + os.urandom(16).hex()
    try:
        with os.fdopen(cache_file(directory, temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL), "w") as output:
            json.dump(value, output)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
    finally:
        with suppress(FileNotFoundError):
            os.unlink(temporary, dir_fd=directory)


def cache_name(client_id: str, scope: str) -> str:
    key = [settings["issuer"].rstrip("/"), client_id, scope]
    return hashlib.sha256(json.dumps(key).encode()).hexdigest() + ".json"


def store_token(
    directory: int, name: str, response: dict[str, Any], validate: Callable[[str], float], *, allow_refresh: bool
) -> tuple[str, float]:
    token = response["access_token"]
    lifetime = float(response["expires_in"])
    if not math.isfinite(lifetime) or lifetime <= 0:
        msg = "The identity provider returned an expired token."
        raise CommandError(msg)
    expiry = min(validate(token), time.time() + lifetime)
    cached = {"access_token": token, "expires_at": expiry}
    if allow_refresh and isinstance(response.get("refresh_token"), str):
        cached["refresh_token"] = response["refresh_token"]
    save_cache(directory, name, cached)
    return token, expiry


def valid_cached_token(cached: dict[str, Any], validate: Callable[[str], float]) -> tuple[str, float] | None:
    try:
        token = cached["access_token"]
        expiry = min(validate(token), float(cached["expires_at"]))
        if expiry > time.time() + 30:
            return token, expiry
    except (CommandError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        return None
    return None


def service_token(workspace: str, scope: str) -> dict[str, Any]:
    filename = os.environ.get("DATALAB_CLIENT_SECRET_FILE")
    if not filename:
        msg = "Set DATALAB_CLIENT_SECRET_FILE to use client-credentials mode."
        raise CommandError(msg)
    secret = Path(filename).expanduser().read_text(encoding="utf-8").strip()
    if not secret:
        msg = "The client-secret file is empty."
        raise CommandError(msg)
    return request_json(
        discover()["token_endpoint"],
        {"client_id": workspace, "client_secret": secret, "grant_type": "client_credentials", "scope": scope},
    )


def device_token(scope: str, refresh_token: str | None) -> dict[str, Any]:
    client = {"client_id": settings["clientId"]}
    if refresh_token:
        discovery = discover()
        try:
            form = {**client, "grant_type": "refresh_token", "refresh_token": refresh_token}
            response = request_json(discovery["token_endpoint"], form)
        except OAuthError as error:
            if error.code != "invalid_grant":
                raise
        else:
            response.setdefault("refresh_token", refresh_token)
            return response
        with login_terminal() as terminal:
            return device_login(discovery, client, scope, terminal)
    with login_terminal() as terminal:
        return device_login(discover(), client, scope, terminal)


def get_token(mode: str, workspace: str, export: str) -> tuple[str, float]:
    shared = mode == "device"
    validate = partial(token_expiry, workspace=workspace, export=export, shared=shared)
    if mode == "token":
        filename = os.environ.get("DATALAB_ACCESS_TOKEN_FILE")
        if not filename:
            msg = "Set DATALAB_ACCESS_TOKEN_FILE to a file containing the export token."
            raise CommandError(msg)
        token = Path(filename).expanduser().read_text(encoding="utf-8").strip()
        return token, validate(token)
    client_id = settings["clientId"] if shared else workspace
    scope = "openid s3_exports" if shared else f"openid {workspace}:s3_{export}"
    name = cache_name(client_id, scope)
    path = cache_path().absolute()
    with cache_directory(path) as directory, cache_lock(directory, name):
        cached = read_cache(directory, name)
        if valid := valid_cached_token(cached, validate):
            return valid
        response = device_token(scope, cached.get("refresh_token")) if shared else service_token(workspace, scope)
        credential = store_token(directory, name, response, validate, allow_refresh=shared)
    message = f"Saved S3 token cache to {str(path / name)!r}."
    try:
        with login_terminal() as terminal:
            print(message, file=terminal, flush=True)
    except (CommandError, OSError):
        with suppress(OSError):
            print(message, file=sys.stderr)
    return credential


def main() -> None:
    if not settings:
        msg = "Download the AWS config for exports from the Workspace R profile menu."
        raise CommandError(msg)
    mode = os.environ.get("DATALAB_S3_AUTH_MODE", "device")
    if mode not in {"device", "client-credentials", "token"}:
        msg = "DATALAB_S3_AUTH_MODE must be device, client-credentials, or token."
        raise CommandError(msg)
    signing_id = os.environ.get("DATALAB_S3_SIGNING_ID", "")
    target = re.fullmatch(r"([a-z0-9][a-z0-9-]*)\.s3\.([a-z][a-z0-9-]{1,38}[a-z0-9])", signing_id)
    if target is None:
        msg = "Set DATALAB_S3_SIGNING_ID using the AWS CLI command for your export."
        raise CommandError(msg)
    workspace, export = target.groups()
    token, expiry = get_token(mode, workspace, export)
    print(
        json.dumps(
            {
                "Version": 1,
                "AccessKeyId": signing_id,
                "SecretAccessKey": signing_id,
                "SessionToken": token,
                "Expiration": datetime.fromtimestamp(expiry, timezone.utc).isoformat(),  # noqa: UP017
            }
        )
    )


if __name__ == "__main__":
    try:
        main()
    except CommandError as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception:
        print("AWS authentication failed. Check the export, credential files, and cache permissions.", file=sys.stderr)
        sys.exit(1)
