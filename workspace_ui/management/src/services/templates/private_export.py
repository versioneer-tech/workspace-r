# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

# ruff: noqa: INP001, T201

"""Private export command template. The UI fills settings when copying."""

import base64
import getpass
import json
import math
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import warnings
from typing import Any

# Filled by the UI before copying. Keep credentials out of this template.
settings: dict[str, Any] = {}
warnings.simplefilter("error", getpass.GetPassWarning)


class CommandError(Exception):
    pass


def secret(prompt: str) -> str:
    value = getpass.getpass(prompt)
    if not value:
        msg = "A credential value is required."
        raise CommandError(msg)
    return value


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


opener = urllib.request.build_opener(NoRedirect())


def request_json(url: str, form: dict[str, str] | None = None) -> dict[str, Any]:
    target = urllib.parse.urlsplit(url)
    if (
        target.scheme != "https"
        or target.netloc != urllib.parse.urlsplit(settings["issuer"]).netloc
        or target.username
        or target.password
        or any(ord(char) < 33 for char in url)
    ):
        msg = "The identity endpoint must use HTTPS on the issuer's host."
        raise CommandError(msg)
    data = urllib.parse.urlencode(form).encode() if form is not None else None
    # HTTPS and issuer host are checked above; the opener rejects redirects.
    request = urllib.request.Request(url, data=data, headers={"Accept": "application/json"})  # noqa: S310
    with opener.open(request, timeout=20) as response:
        return json.load(response)


def login() -> dict[str, Any]:
    issuer = settings["issuer"].rstrip("/")
    discovery = request_json(issuer + "/.well-known/openid-configuration")
    if discovery.get("issuer", "").rstrip("/") != issuer:
        msg = "Identity discovery returned a different issuer."
        raise CommandError(msg)
    credentials = {"client_id": settings["clientId"], "client_secret": secret("Workspace client secret: ")}
    scope = "openid " + settings["clientId"] + ":s3_" + settings["exportName"]
    if settings["mode"] == "service":
        return request_json(discovery["token_endpoint"], {**credentials, "grant_type": "client_credentials", "scope": scope})
    device = request_json(discovery["device_authorization_endpoint"], {**credentials, "scope": scope})
    print("Open " + device["verification_uri"] + " and enter code " + device["user_code"], file=sys.stderr)
    lifetime = float(device["expires_in"])
    interval = float(device.get("interval", 5))
    if not math.isfinite(lifetime) or lifetime <= 0 or not math.isfinite(interval) or interval < 0:
        msg = "Invalid device login timing."
        raise CommandError(msg)
    deadline = time.monotonic() + min(lifetime, 900)
    interval = max(1, interval)
    while time.monotonic() < deadline:
        time.sleep(min(interval, max(0, deadline - time.monotonic())))
        if time.monotonic() >= deadline:
            break
        try:
            return request_json(
                discovery["token_endpoint"],
                {**credentials, "grant_type": "urn:ietf:params:oauth:grant-type:device_code", "device_code": device["device_code"]},
            )
        except urllib.error.HTTPError as error:
            result = json.load(error).get("error")
            if result == "slow_down":
                interval += 5
            elif result != "authorization_pending":
                msg = "Browser login was denied or expired."
                raise CommandError(msg) from None
    msg = "Browser login timed out. Run the command again."
    raise CommandError(msg)


def check_token(token: str) -> str:
    # The HTTPS token response is trusted here; the S3 service verifies the JWT signature.
    part = token.split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    expected_role = "s3_" + settings["exportName"]
    roles = claims.get("resource_access", {}).get(settings["clientId"], {}).get("roles", [])
    audiences = claims.get("aud", [])
    audiences = [audiences] if isinstance(audiences, str) else audiences
    expires = float(claims["exp"])
    if (
        set(roles) != {expected_role}
        or settings["clientId"] not in audiences
        or claims.get("iss", "").rstrip("/") != settings["issuer"].rstrip("/")
        or not math.isfinite(expires)
        or expires <= time.time()
    ):
        msg = "The token is expired or does not contain only the selected workspace export role."
        raise CommandError(msg)
    return token


def main() -> int:
    if not settings:
        msg = "Copy the command from the workspace UI to fill the export settings."
        raise CommandError(msg)
    aws = shutil.which("aws")
    if aws is None:
        msg = "Install the AWS CLI before running this command."
        raise CommandError(msg)
    endpoint = urllib.parse.urlsplit(settings["endpoint"])
    if (
        endpoint.scheme != "https"
        or not endpoint.hostname
        or endpoint.username
        or endpoint.password
        or any(ord(char) < 33 for char in settings["endpoint"])
    ):
        msg = "The S3 endpoint must be an HTTPS URL without embedded credentials."
        raise CommandError(msg)
    region = settings.get("region")
    if not region:
        print("S3 region: ", end="", file=sys.stderr, flush=True)
        with open("/dev/tty", encoding="utf-8") as terminal:
            region = terminal.readline().strip()
    if not region:
        msg = "An S3 region is required."
        raise CommandError(msg)
    env = {name: value for name, value in os.environ.items() if not name.startswith("AWS_") and name != "BOTO_CONFIG"}
    token = login()["access_token"] if settings["mode"] in {"device", "service"} else secret("Export access token: ")
    env["AWS_ACCESS_KEY_ID"] = settings["signingId"]
    env["AWS_SECRET_ACCESS_KEY"] = settings["signingId"]
    env["AWS_SESSION_TOKEN"] = check_token(token)
    with tempfile.TemporaryDirectory(prefix="workspace-s3-") as directory:
        config = pathlib.Path(directory) / "config"
        config.write_text("[default]\ns3 =\n    addressing_style = path\n")
        credentials = pathlib.Path(directory) / "credentials"
        credentials.touch(mode=0o600)
        config.chmod(0o600)
        env.update(
            AWS_CONFIG_FILE=str(config),
            AWS_SHARED_CREDENTIALS_FILE=str(credentials),
            AWS_PROFILE="default",
            AWS_DEFAULT_PROFILE="default",
            AWS_EC2_METADATA_DISABLED="true",
            AWS_PAGER="",
            AWS_CLI_AUTO_PROMPT="off",
            BOTO_CONFIG=os.devnull,
        )
        command = [aws, "--endpoint-url", settings["endpoint"], "--region", region]
        # Use the resolved AWS executable and literal arguments without a shell.
        return subprocess.run([*command, "s3", "ls", "s3://" + settings["bucket"] + "/"], env=env, check=False).returncode  # noqa: S603


if __name__ == "__main__":
    try:
        sys.exit(main())
    except CommandError as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception:
        print("S3 command failed. Check the endpoint, credentials, export permission, and login availability.", file=sys.stderr)
        sys.exit(1)
