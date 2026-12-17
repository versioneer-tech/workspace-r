import type { Connection } from '../models/models'
import configTemplate from './templates/aws-config.ini?raw'
import privateExportTemplate from './templates/private_export.py?raw'

export interface S3CommandOptions {
  endpoint: string
  bucket: string
  region?: string | undefined
  mode: 'bucket' | 'public' | 'private'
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

function httpsUrl(value: string): void {
  const url = new URL(value)
  if (url.protocol !== 'https:' || !url.hostname || url.username || url.password
    || Array.from(value).some(char => char.charCodeAt(0) < 33 || char.charCodeAt(0) === 127)) {
    throw new Error('An HTTPS URL without embedded credentials is required.')
  }
}

export function awsCliCommand(settings: S3CommandOptions): string {
  if (!settings.endpoint || !settings.bucket) throw new Error('S3 endpoint and bucket are required.')
  httpsUrl(settings.endpoint)
  if (settings.mode === 'private') throw new Error('Download the AWS config for a private export.')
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

function configLine(key: string, value: string): string {
  if (Array.from(value).some(char => char.charCodeAt(0) < 32 || char.charCodeAt(0) === 127) || value.trim() !== value) {
    throw new Error('An AWS config value contains invalid characters.')
  }
  return `${key} = ${value}`
}

function credentialProcess(settings: S3CommandOptions): string {
  const { issuer, clientId, exportName, signingId } = settings
  if (!issuer || !clientId || !exportName || !signingId) {
    throw new Error('Private export login metadata is not available.')
  }
  httpsUrl(issuer)
  const script = privateExportTemplate.replace(
    'settings: dict[str, Any] = {}',
    () => `settings: dict[str, Any] = json.loads(${JSON.stringify(JSON.stringify({ issuer, clientId, exportName, signingId }))})`,
  )
  // Keep the Python source and provider metadata in a single quoted argument.
  const encoded = btoa(Array.from(new TextEncoder().encode(script), byte => String.fromCharCode(byte)).join(''))
  return `credential_process = python3 -I -c "import base64; exec(base64.b64decode('${encoded}'))"`
}

export function awsConfigDownload(settings: S3CommandOptions): { filename: string; data: string; mimeType: string } {
  if (!settings.endpoint || !settings.bucket) throw new Error('S3 endpoint and bucket are required.')
  httpsUrl(settings.endpoint)
  const filename = settings.bucket.replace(/[^a-zA-Z0-9._-]/g, '-') + '-aws'
  const profileSettings = settings.region ? [configLine('region', settings.region)] : []
  if (settings.mode === 'bucket') {
    if (!settings.accessKeyId || !settings.secretAccessKey) throw new Error('S3 bucket credentials are not available.')
    profileSettings.push(configLine('aws_access_key_id', settings.accessKeyId), configLine('aws_secret_access_key', settings.secretAccessKey))
    if (settings.sessionToken) profileSettings.push(configLine('aws_session_token', settings.sessionToken))
  } else if (settings.mode === 'public') {
    profileSettings.push('# Use this config with aws --no-sign-request.')
  } else {
    profileSettings.push('# DATALAB_S3_AUTH_MODE selects device, client-credentials, or token.', credentialProcess(settings))
  }
  const config = configTemplate.replace(/\{\{(endpoint|profileSettings)\}\}/g,
    (_match, field: string) => field === 'endpoint' ? settings.endpoint : profileSettings.join('\n'))
  return { filename: `${filename}.config`, data: config, mimeType: 'text/plain;charset=utf-8' }
}
