import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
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

const endpoint = 'https://data.example.org'
const publicExport: S3CommandOptions = { mode: 'public', endpoint, bucket: 'imagery' }
const privateExport: S3CommandOptions = {
  ...publicExport, mode: 'private', region: 'test-region', signingId: 'ws-alice.s3.imagery', username: 'test',
}
const bucket: S3CommandOptions = {
  mode: 'bucket', endpoint, bucket: 'test-bucket', accessKeyId: 'test-key', secretAccessKey: 'test-secret',
}
const connection: Connection = {
  name: 'primary', type: 's3', ready: true, endpoint,
  credentials: { AWS_ACCESS_KEY_ID: 'test-key', AWS_SECRET_ACCESS_KEY: 'test-secret' },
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

test('public exports use unsigned requests even when a region is published', () => {
  for (const region of ['test-region', undefined]) {
    assert.deepEqual(runShellCommand({ ...publicExport, region }).slice(3), [
      's3', 'ls', 's3://imagery/', '--endpoint-url', endpoint, '--no-sign-request',
    ])
  }
})

test('bucket commands replace inherited credentials and use the published region', () => {
  const session = { credentials: { ...connection.credentials, AWS_SESSION_TOKEN: 'test-session' } }
  for (const settings of [connection, { ...connection, ...session }]) {
    for (const source of [settings, { ...settings, region: 'test-region' }]) {
      const options = bucketCommandOptions('test-bucket', [source])
      assert.ok(options)
      assert.deepEqual(runShellCommand(options), [
        'test-key', 'test-secret', source.credentials?.AWS_SESSION_TOKEN ?? '',
        's3', 'ls', 's3://test-bucket/', '--endpoint-url', endpoint,
        ...(source.region ? ['--region', source.region] : []),
      ])
    }
  }
})

test('bucket actions require a ready connection with both keys', () => {
  for (const unavailable of [
    { ...connection, ready: false }, { ...connection, resolution_error: 'Unavailable' }, { ...connection, endpoint: '' },
    { name: 'primary', type: 's3', ready: true, endpoint },
    { ...connection, credentials: { AWS_ACCESS_KEY_ID: 'test-key' } },
    { ...connection, credentials: { AWS_SECRET_ACCESS_KEY: 'test-secret' } },
  ]) {
    assert.equal(bucketCommandOptions('test-bucket', [unavailable]), undefined)
    assert.throws(() => awsConfigDownload('ws-example', unavailable))
  }
  const incomplete = { ...bucket, secretAccessKey: undefined }
  assert.throws(() => awsCliCommand(incomplete))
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

test('downloaded bucket profiles use the published S3 service and the selected credentials', () => {
  const files = {
    bucket: awsConfigDownload('ws-example', connection),
    session: awsConfigDownload('ws-example', { ...connection, credentials: { ...connection.credentials, AWS_SESSION_TOKEN: 'test-session' } }),
  }
  assert.equal(files.bucket.filename, 'ws-example.awsconfig')
  const testFile = fileURLToPath(new URL('./s3_credentials.py', import.meta.url))
  const checks = spawnSync('python3', ['-I', testFile], {
    input: JSON.stringify(files), encoding: 'utf8', env: { PATH: '/usr/local/bin:/usr/bin:/bin' },
  })
  assert.equal(checks.status, 0, checks.stdout + checks.stderr)
})

test('private export commands select the shared profile and supply a signing region', () => {
  for (const [region, expectedRegion] of [['test-region', 'test-region'], [undefined, 'us-east-1']]) {
    const command = awsCliCommand({ ...privateExport, region })
    const result = spawnSync('bash', ['--noprofile', '--norc', '-c', `
aws() { printf '%s\\0' "$AWS_CONFIG_FILE" "$AWS_SHARED_CREDENTIALS_FILE" "$DATALAB_S3_SIGNING_ID" "$@"; }
${command}
`], { encoding: 'utf8', env: {} })
    assert.equal(result.status, 0, result.stderr)
    assert.deepEqual(result.stdout.split('\0').slice(0, -1), [
      './test.exports.awsconfig', '/dev/null', 'ws-alice.s3.imagery',
      's3', 'ls', 's3://imagery/', '--endpoint-url', endpoint, '--region', expectedRegion, '--profile', 'datalab-exports',
    ])
  }
  assert.throws(() => awsCliCommand({ ...privateExport, signingId: undefined }))
})

test('AWS actions reject unsafe endpoints and multiline config values', () => {
  for (const endpoint of ['http://data.example.org', 'https://user:secret@data.example.org', 'https://data.example.org/\nvalue']) {
    assert.throws(() => awsConfigDownload('ws-example', { ...connection, endpoint }))
    for (const settings of [publicExport, bucket, privateExport]) assert.throws(() => awsCliCommand({ ...settings, endpoint }))
  }
  assert.throws(() => awsConfigDownload('ws-example', { ...connection, credentials: { ...connection.credentials, AWS_SECRET_ACCESS_KEY: 'value\n[profile injected]' } }))
  assert.throws(() => awsConfigDownload('ws-example', { ...connection, region: 'us-east-1\n[profile injected]' }))
})
