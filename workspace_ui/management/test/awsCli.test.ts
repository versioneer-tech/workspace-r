import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import test from 'node:test'
import type { Connection } from '../src/models/models'
import type { S3CommandOptions } from '../src/services/awsCli'

const rawImports = registerHooks({
  load(url, context, nextLoad) {
    if (url.endsWith('.py?raw')) {
      return { format: 'module', shortCircuit: true, source: `export default ${JSON.stringify(readFileSync(new URL(url), 'utf8'))}` }
    }
    return nextLoad(url, context)
  },
})
// @ts-expect-error Node needs the TypeScript file extension.
const { awsCliCommand, bucketCommandOptions } = await import('../src/services/awsCli.ts')
rawImports.deregister()

const options: S3CommandOptions = {
  mode: 'device', endpoint: 'https://data.example.org', bucket: 'imagery', region: 'test-region',
  issuer: 'https://iam.example.org/realms/workspaces', clientId: 'ws-alice', exportName: 'imagery', signingId: 'ws-alice.s3.imagery',
}

function runShellCommand(settings: S3CommandOptions) {
  const command = awsCliCommand(settings)
  assert.equal(command.includes('\n'), false)
  const result = spawnSync('bash', ['--noprofile', '--norc', '-c', `
aws() { printf '%s\\0' "$AWS_ACCESS_KEY_ID" "$AWS_SECRET_ACCESS_KEY" "$AWS_SESSION_TOKEN" "$@"; }
${command}
`], {
    encoding: 'utf8',
    env: { AWS_ACCESS_KEY_ID: 'unrelated-key', AWS_SECRET_ACCESS_KEY: 'unrelated-secret', AWS_SESSION_TOKEN: 'unrelated-token' },
  })
  assert.equal(result.status, 0, result.stderr)
  assert.equal(result.stderr, '')
  return result.stdout.split('\0').slice(0, -1)
}

function runCommand(settings: S3CommandOptions, scenario: Record<string, unknown> = {}) {
  const command = awsCliCommand(settings)
  assert.equal(spawnSync('bash', ['-n'], { input: command, encoding: 'utf8' }).status, 0)
  const source = command.split('\n').slice(1, -2).join('\n')
  const harness = `
import base64, builtins, configparser, getpass, io, json, os, pathlib, shutil, subprocess, time, urllib.error, urllib.parse, urllib.request
scenario = json.loads(${JSON.stringify(JSON.stringify(scenario))})
expected = json.loads(${JSON.stringify(JSON.stringify(settings))})
source = json.loads(${JSON.stringify(JSON.stringify(source))})
original_open = builtins.open
builtins.open = lambda file, *args, **kwargs: io.StringIO("test-region\\n") if file == "/dev/tty" else original_open(file, *args, **kwargs)
os.environ = {"PATH": "/test", "KEEP": "kept", "AWS_SESSION_TOKEN": "unrelated-token", "AWS_PROFILE": "unrelated-profile",
              "AWS_ACCESS_KEY_ID": "unrelated-key", "AWS_CONFIG_FILE": "/unread/config", "BOTO_CONFIG": "/unread/boto"}
getpass.getpass = lambda prompt: "test-secret"
shutil.which = lambda name: "/test/aws"
waits, calls, requests, directories = [], [], [], []
time.sleep = lambda seconds: waits.append(seconds)
claims = {"aud": ["ws-alice"], "iss": expected["issuer"], "exp": time.time() + 300,
          "resource_access": {"ws-alice": {"roles": scenario.get("roles", ["s3_imagery"])}}}
token = "test." + base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=") + ".test"
if expected["mode"] == "token":
    getpass.getpass = lambda prompt: token

class Opener:
    def open(self, request, timeout):
        assert timeout == 20
        form = urllib.parse.parse_qs(request.data.decode()) if request.data else {}
        requests.append(form)
        if request.full_url.endswith("openid-configuration"):
            return io.StringIO(json.dumps({"issuer": expected["issuer"], "token_endpoint": expected["issuer"] + "/token",
                                          "device_authorization_endpoint": expected["issuer"] + "/device"}))
        assert form["client_secret"] == ["test-secret"]
        if request.full_url.endswith("/device"):
            assert form["scope"] == ["openid ws-alice:s3_imagery"]
            return io.StringIO(json.dumps({"device_code": "test-device", "user_code": "TEST-CODE", "verification_uri": "https://iam.example.org/verify",
                                          "expires_in": 300, "interval": 1}))
        grant = form["grant_type"][0]
        if expected["mode"] == "service":
            assert grant == "client_credentials" and form["scope"] == ["openid ws-alice:s3_imagery"]
        else:
            assert grant == "urn:ietf:params:oauth:grant-type:device_code" and form["device_code"] == ["test-device"]
            polls = sum("grant_type" in value for value in requests)
            errors = scenario.get("errors", ["authorization_pending", "slow_down"])
            if polls <= len(errors):
                raise urllib.error.HTTPError(request.full_url, 400, "OAuth error", {}, io.BytesIO(json.dumps({"error": errors[polls - 1]}).encode()))
        return io.StringIO(json.dumps({"access_token": token, "expires_in": 300}))

urllib.request.build_opener = lambda *handlers: Opener()

def run(arguments, env, check):
    assert check is False
    assert arguments == ["/test/aws", "--endpoint-url", expected["endpoint"], "--region", "test-region",
                         "s3", "ls", "s3://" + expected["bucket"] + "/"]
    config = pathlib.Path(env["AWS_CONFIG_FILE"])
    parsed = configparser.ConfigParser()
    parsed.read(config)
    assert "addressing_style = path" in parsed["default"]["s3"]
    assert config.stat().st_mode & 0o777 == 0o600
    assert config.parent.stat().st_mode & 0o777 == 0o700
    assert pathlib.Path(env["AWS_SHARED_CREDENTIALS_FILE"]).read_text() == ""
    assert env["AWS_PROFILE"] == "default" and env["AWS_DEFAULT_PROFILE"] == "default"
    assert env["KEEP"] == "kept" and env["BOTO_CONFIG"] == os.devnull and env["AWS_EC2_METADATA_DISABLED"] == "true"
    assert env["AWS_ACCESS_KEY_ID"] == env["AWS_SECRET_ACCESS_KEY"] == expected["signingId"]
    assert env["AWS_SESSION_TOKEN"] == token
    directories.append(config.parent)
    calls.append(arguments)
    return type("Result", (), {"returncode": scenario.get("aws_exit", 0)})()

subprocess.run = run
try:
    exec(compile(source, "copied-command", "exec"), {"__name__": "__main__"})
except SystemExit as result:
    assert result.code == scenario.get("exit", scenario.get("aws_exit", 0)), result.code
assert bool(calls) is scenario.get("called", True)
assert all(not directory.exists() for directory in directories)
assert os.environ["AWS_PROFILE"] == "unrelated-profile" and os.environ["AWS_SESSION_TOKEN"] == "unrelated-token"
if expected["mode"] == "device" and scenario.get("called", True):
    assert waits == [1, 1, 6], waits
if expected["mode"] == "token":
    assert not requests
print("verified")
`
  const result = spawnSync('python3', ['-c', harness], { encoding: 'utf8' })
  assert.equal(result.status, 0, result.stderr + result.stdout)
  assert.equal(result.stdout.trim(), 'verified')
  assert.equal(result.stderr.includes('test-secret'), false)
  return command
}

test('public exports copy an unsigned one-line command without credentials or region input', () => {
  for (const region of ['test-region', undefined]) {
    const settings: S3CommandOptions = { mode: 'public', endpoint: options.endpoint, bucket: options.bucket, region }
    assert.deepEqual(runShellCommand(settings).slice(3), ['s3', 'ls', 's3://imagery/', '--endpoint-url', options.endpoint, '--no-sign-request'])
  }
})

test('bucket commands copy published credentials and replace an inherited session token', () => {
  const credentials = { AWS_ACCESS_KEY_ID: 'test-key', AWS_SECRET_ACCESS_KEY: 'test-secret' }
  for (const sessionToken of [undefined, 'test-session']) {
    for (const region of [undefined, 'test-region']) {
      const connection: Connection = {
        name: 'primary', type: 's3', ready: true, endpoint: options.endpoint, ...(region ? { region } : {}),
        credentials: { ...credentials, ...(sessionToken ? { AWS_SESSION_TOKEN: sessionToken } : {}) },
      }
      const settings = bucketCommandOptions('test-bucket', [connection])
      assert.ok(settings)
      assert.deepEqual(runShellCommand(settings), [
        'test-key', 'test-secret', sessionToken ?? '', 's3', 'ls', 's3://test-bucket/', '--endpoint-url', options.endpoint,
        ...(region ? ['--region', region] : []),
      ])
    }
  }
})

test('bucket copying waits for ready connections with complete credentials', () => {
  const connection: Connection = {
    name: 'primary', type: 's3', ready: true, endpoint: options.endpoint,
    credentials: { AWS_ACCESS_KEY_ID: 'test-key', AWS_SECRET_ACCESS_KEY: 'test-secret' },
  }
  for (const unavailable of [
    { ...connection, ready: false }, { ...connection, resolution_error: 'Unavailable' }, { ...connection, endpoint: '' },
    { name: 'primary', type: 's3', ready: true, endpoint: options.endpoint },
    { ...connection, credentials: { AWS_ACCESS_KEY_ID: 'test-key' } },
    { ...connection, credentials: { AWS_SECRET_ACCESS_KEY: 'test-secret' } },
  ]) {
    assert.equal(bucketCommandOptions('test-bucket', [unavailable]), undefined)
  }
  assert.throws(() => awsCliCommand({ ...options, mode: 'bucket', accessKeyId: 'test-key' }))
})

test('one-line commands preserve shell metacharacters as literal argument and credential values', () => {
  const value = "test'\"$(printf injected)`printf injected`; spaced"
  const settings: S3CommandOptions = {
    mode: 'bucket', endpoint: "https://data.example.org/test'$(printf%20injected)", bucket: value, region: value,
    accessKeyId: value, secretAccessKey: value, sessionToken: value,
  }
  assert.deepEqual(runShellCommand(settings), [
    value, value, value, 's3', 'ls', `s3://${value}/`, '--endpoint-url', settings.endpoint, '--region', value,
  ])
  assert.deepEqual(runShellCommand({ ...settings, mode: 'public' }).slice(3), [
    's3', 'ls', `s3://${value}/`, '--endpoint-url', settings.endpoint, '--no-sign-request',
  ])
})

test('private device login requests only the selected export and handles OAuth polling', () => {
  runCommand(options)
  runCommand({ ...options, region: undefined })
  runCommand({ ...options, mode: 'service' })
  runCommand({ ...options, mode: 'token' })
  runCommand({ ...options, bucket: "test'\"$&`printf injected`\nWORKSPACE_S3\nspaced" })
})

test('failed login and broader tokens never invoke AWS CLI', () => {
  runCommand(options, { roles: ['s3_imagery', 'ws_admin'], called: false, exit: 1 })
  runCommand(options, { errors: ['access_denied'], called: false, exit: 1 })
})

test('AWS failures propagate and still remove temporary configuration', () => {
  runCommand(options, { aws_exit: 9 })
})

test('commands reject missing private metadata and invalid endpoints', () => {
  assert.throws(() => awsCliCommand({ ...options, signingId: undefined }))
  for (const mode of ['public', 'bucket', 'device'] as const) {
    for (const endpoint of ['http://data.example.org', 'https://user:secret@data.example.org', 'https://data.example.org/"\nWORKSPACE_S3\n$(echo unsafe)']) {
      assert.throws(() => awsCliCommand({ ...options, mode, endpoint }))
    }
  }
})
