import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { registerHooks } from 'node:module'
import test from 'node:test'
import type { Connection } from '../src/models/models'
import type { S3CommandOptions } from '../src/services/awsCli'

const rawImports = registerHooks({
  load(url, context, nextLoad) {
    if (url.endsWith('?raw')) {
      return { format: 'module', shortCircuit: true, source: `export default ${JSON.stringify(readFileSync(new URL(url), 'utf8'))}` }
    }
    return nextLoad(url, context)
  },
})
// @ts-expect-error Node needs the TypeScript file extension.
const { awsCliCommand, awsConfigDownload, bucketCommandOptions } = await import('../src/services/awsCli.ts')
rawImports.deregister()

const options: S3CommandOptions = {
  mode: 'private', endpoint: 'https://data.example.org', bucket: 'imagery', region: 'test-region',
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

test('public and static configurations use the published endpoint and keep credentials scoped to the file', () => {
  const publicFile = awsConfigDownload({ ...options, mode: 'public' })
  assert.equal(publicFile.filename, 'imagery-aws.config')
  assert.equal(typeof publicFile.data, 'string')
  assert.match(String(publicFile.data), /endpoint_url = https:\/\/data\.example\.org/)
  assert.match(String(publicFile.data), /addressing_style = path/)
  assert.match(String(publicFile.data), /--no-sign-request/)
  assert.doesNotMatch(String(publicFile.data), /aws_(access_key_id|secret_access_key|session_token)|credential_process/)

  const keys: S3CommandOptions = { ...options, mode: 'bucket', accessKeyId: 'test-key', secretAccessKey: 'test-secret' }
  assert.doesNotMatch(String(awsConfigDownload(keys).data), /aws_session_token/)
  assert.match(String(awsConfigDownload({ ...keys, sessionToken: 'test-session' }).data),
    /aws_access_key_id = test-key\naws_secret_access_key = test-secret\naws_session_token = test-session/)
  assert.throws(() => awsConfigDownload({ ...keys, secretAccessKey: 'value\n[profile injected]' }))
})

test('one private AWS config embeds the helper for all login modes', () => {
  const result = awsConfigDownload({ ...options, secretAccessKey: 'test-excluded-secret' })
  assert.equal(result.filename, 'imagery-aws.config')
  assert.match(result.data, /^credential_process = python3 -I -c .+$/m)
  const directory = mkdtempSync(join(tmpdir(), 's3 test '))
  try {
    writeFileSync(join(directory, result.filename), result.data)
    const testFile = fileURLToPath(new URL('./s3_credentials.py', import.meta.url))
    const checks = spawnSync('python3', ['-B', testFile, join(directory, result.filename)], {
      encoding: 'utf8',
      env: { PATH: '/usr/local/bin:/usr/bin:/bin' },
    })
    assert.equal(checks.status, 0, checks.stdout + checks.stderr)
  } finally {
    rmSync(directory, { recursive: true, force: true })
  }
})

test('AWS actions reject missing metadata and invalid endpoints', () => {
  assert.throws(() => awsCliCommand(options))
  assert.throws(() => awsConfigDownload({ ...options, signingId: undefined }))
  for (const mode of ['public', 'bucket', 'private'] as const) {
    for (const endpoint of ['http://data.example.org', 'https://user:secret@data.example.org', 'https://data.example.org/"\nvalue']) {
      assert.throws(() => awsConfigDownload({ ...options, mode, endpoint }))
    }
  }
})
