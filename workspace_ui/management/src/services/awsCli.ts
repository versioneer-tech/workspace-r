import type { Connection } from '../models/models'

export interface S3CommandOptions {
  endpoint: string
  bucket: string
  region?: string | undefined
  mode: 'bucket' | 'public' | 'device' | 'service' | 'token'
  accessKeyId?: string | undefined
  secretAccessKey?: string | undefined
  sessionToken?: string | undefined
  signingId?: string | undefined
  issuer?: string | undefined
  clientId?: string | undefined
  exportName?: string | undefined
}

export function bucketCommandOptions(bucket: string, connections: readonly Connection[]): S3CommandOptions | undefined {
  const connection = connections.find(connection => connection.ready && !connection.resolution_error && connection.endpoint
    && connection.credentials?.AWS_ACCESS_KEY_ID && connection.credentials.AWS_SECRET_ACCESS_KEY)
  if (!connection?.endpoint || !connection.credentials) return undefined
  return {
    mode: 'bucket', endpoint: connection.endpoint, region: connection.region, bucket,
    accessKeyId: connection.credentials.AWS_ACCESS_KEY_ID,
    secretAccessKey: connection.credentials.AWS_SECRET_ACCESS_KEY,
    sessionToken: connection.credentials.AWS_SESSION_TOKEN,
  }
}

function shellQuote(value: string): string {
  return "'" + value.replaceAll("'", "'\"'\"'") + "'"
}

const deviceLogin = String.raw`
def request_json(url, form=None):
    target = urllib.parse.urlsplit(url)
    if (target.scheme != "https" or target.netloc != urllib.parse.urlsplit(settings["issuer"]).netloc
            or target.username or target.password or any(ord(char) < 33 for char in url)):
        raise CommandError("The identity endpoint must use HTTPS on the issuer's host.")
    data = urllib.parse.urlencode(form).encode() if form is not None else None
    request = urllib.request.Request(url, data=data, headers={"Accept": "application/json"})
    with opener.open(request, timeout=20) as response:
        return json.load(response)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def login():
    issuer = settings["issuer"].rstrip("/")
    discovery = request_json(issuer + "/.well-known/openid-configuration")
    if discovery.get("issuer", "").rstrip("/") != issuer:
        raise CommandError("Identity discovery returned a different issuer.")
    credentials = {"client_id": settings["clientId"], "client_secret": secret("Workspace client secret: ")}
    scope = "openid " + settings["clientId"] + ":s3_" + settings["exportName"]
    if settings["mode"] == "service":
        return request_json(discovery["token_endpoint"], {**credentials, "grant_type": "client_credentials", "scope": scope})
    device = request_json(discovery["device_authorization_endpoint"], {**credentials, "scope": scope})
    print("Open " + device["verification_uri"] + " and enter code " + device["user_code"], file=sys.stderr)
    lifetime = float(device["expires_in"])
    interval = float(device.get("interval", 5))
    if not math.isfinite(lifetime) or lifetime <= 0 or not math.isfinite(interval) or interval < 0:
        raise CommandError("Invalid device login timing.")
    deadline = time.monotonic() + min(lifetime, 900)
    interval = max(1, interval)
    while time.monotonic() < deadline:
        time.sleep(min(interval, max(0, deadline - time.monotonic())))
        if time.monotonic() >= deadline:
            break
        try:
            return request_json(discovery["token_endpoint"], {
                **credentials, "grant_type": "urn:ietf:params:oauth:grant-type:device_code", "device_code": device["device_code"],
            })
        except urllib.error.HTTPError as error:
            result = json.load(error).get("error")
            if result == "slow_down":
                interval += 5
            elif result != "authorization_pending":
                raise CommandError("Browser login was denied or expired.") from None
    raise CommandError("Browser login timed out. Run the command again.")


opener = urllib.request.build_opener(NoRedirect())
`

const validateToken = String.raw`
def check_token(token):
    # The HTTPS token response is trusted here; the S3 service verifies the JWT signature.
    part = token.split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    expected_role = "s3_" + settings["exportName"]
    roles = claims.get("resource_access", {}).get(settings["clientId"], {}).get("roles", [])
    audiences = claims.get("aud", [])
    audiences = [audiences] if isinstance(audiences, str) else audiences
    expires = float(claims["exp"])
    if (set(roles) != {expected_role} or settings["clientId"] not in audiences
            or claims.get("iss", "").rstrip("/") != settings["issuer"].rstrip("/")
            or not math.isfinite(expires) or expires <= time.time()):
        raise CommandError("The token is expired or does not contain only the selected workspace export role.")
    return token
`

export function awsCliCommand(settings: S3CommandOptions): string {
  const authenticatedExport = ['device', 'service', 'token'].includes(settings.mode)
  if (!settings.endpoint || !settings.bucket) throw new Error('S3 endpoint and bucket are required.')
  const endpoint = new URL(settings.endpoint)
  if (endpoint.protocol !== 'https:' || !endpoint.hostname || endpoint.username || endpoint.password
    || Array.from(settings.endpoint).some(char => char.charCodeAt(0) < 33)) {
    throw new Error('The S3 endpoint must be an HTTPS URL without embedded credentials.')
  }
  if (settings.mode === 'public' || settings.mode === 'bucket') {
    const command = ['aws', 's3', 'ls', shellQuote(`s3://${settings.bucket}/`), '--endpoint-url', shellQuote(settings.endpoint)]
    if (settings.mode === 'public') return [...command, '--no-sign-request'].join(' ')
    if (!settings.accessKeyId || !settings.secretAccessKey) throw new Error('S3 bucket credentials are not available.')
    if (settings.region) command.push('--region', shellQuote(settings.region))
    return [
      `AWS_ACCESS_KEY_ID=${shellQuote(settings.accessKeyId)}`,
      `AWS_SECRET_ACCESS_KEY=${shellQuote(settings.secretAccessKey)}`,
      `AWS_SESSION_TOKEN=${shellQuote(settings.sessionToken ?? '')}`,
      ...command,
    ].join(' ')
  }
  if (authenticatedExport && (!settings.signingId || !settings.issuer || !settings.clientId || !settings.exportName)) {
    throw new Error('Private export login metadata is not available.')
  }
  const login = settings.mode === 'device' || settings.mode === 'service'
  return `python3 - <<'WORKSPACE_S3'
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

settings = json.loads(${JSON.stringify(JSON.stringify(settings))})
warnings.simplefilter("error", getpass.GetPassWarning)


class CommandError(Exception):
    pass


def secret(prompt):
    value = getpass.getpass(prompt)
    if not value:
        raise CommandError("A credential value is required.")
    return value
${login ? deviceLogin : ''}${authenticatedExport ? validateToken : ''}

def main():
    aws = shutil.which("aws")
    if aws is None:
        raise CommandError("Install the AWS CLI before running this command.")
    endpoint = urllib.parse.urlsplit(settings["endpoint"])
    if (endpoint.scheme != "https" or not endpoint.hostname or endpoint.username or endpoint.password
            or any(ord(char) < 33 for char in settings["endpoint"])):
        raise CommandError("The S3 endpoint must be an HTTPS URL without embedded credentials.")
    region = settings.get("region")
    if not region:
        print("S3 region: ", end="", file=sys.stderr, flush=True)
        with open("/dev/tty", encoding="utf-8") as terminal:
            region = terminal.readline().strip()
    if not region:
        raise CommandError("An S3 region is required.")
    env = {name: value for name, value in os.environ.items() if not name.startswith("AWS_") and name != "BOTO_CONFIG"}
    token = ${login ? 'login()["access_token"]' : 'secret("Export access token: ")'}
    env["AWS_ACCESS_KEY_ID"] = settings["signingId"]
    env["AWS_SECRET_ACCESS_KEY"] = settings["signingId"]
    env["AWS_SESSION_TOKEN"] = check_token(token)
    with tempfile.TemporaryDirectory(prefix="workspace-s3-") as directory:
        config = pathlib.Path(directory) / "config"
        config.write_text("[default]\\ns3 =\\n    addressing_style = path\\n")
        credentials = pathlib.Path(directory) / "credentials"
        credentials.touch(mode=0o600)
        config.chmod(0o600)
        env.update(AWS_CONFIG_FILE=str(config), AWS_SHARED_CREDENTIALS_FILE=str(credentials),
                   AWS_PROFILE="default", AWS_DEFAULT_PROFILE="default", AWS_EC2_METADATA_DISABLED="true",
                   AWS_PAGER="", AWS_CLI_AUTO_PROMPT="off", BOTO_CONFIG=os.devnull)
        command = [aws, "--endpoint-url", settings["endpoint"], "--region", region]
        return subprocess.run(command + ["s3", "ls", "s3://" + settings["bucket"] + "/"], env=env, check=False).returncode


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
WORKSPACE_S3
`
}
