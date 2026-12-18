import type { Connection } from '../models/models'
import configTemplate from './templates/aws-config.ini?raw'

export interface S3CommandOptions {
  endpoint: string
  bucket: string
  region?: string | undefined
  mode: 'bucket' | 'public' | 'private'
  accessKeyId?: string | undefined
  secretAccessKey?: string | undefined
  sessionToken?: string | undefined
  signingId?: string | undefined
  username?: string | undefined
}

export function bucketConnectionSettings(connection: Connection) {
  const { endpoint, region, credentials } = connection
  const accessKeyId = credentials?.AWS_ACCESS_KEY_ID
  const secretAccessKey = credentials?.AWS_SECRET_ACCESS_KEY
  if (!connection.ready || connection.resolution_error || !endpoint || !accessKeyId || !secretAccessKey) return undefined
  return {
    endpoint, region, accessKeyId, secretAccessKey, sessionToken: credentials?.AWS_SESSION_TOKEN,
  }
}

export function bucketCommandOptions(bucket: string, connections: readonly Connection[]): S3CommandOptions | undefined {
  for (const connection of connections) {
    const settings = bucketConnectionSettings(connection)
    if (settings) return { mode: 'bucket', bucket, ...settings }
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
  const command = ['aws', 's3', 'ls', shellQuote(`s3://${settings.bucket}/`), '--endpoint-url', shellQuote(settings.endpoint)]
  if (settings.mode === 'public') return [...command, '--no-sign-request'].join(' ')
  const region = settings.region || (settings.mode === 'private' ? 'us-east-1' : undefined)
  if (region) command.push('--region', shellQuote(region))
  if (settings.mode === 'private') {
    if (!settings.signingId) throw new Error('The export signing ID is not available.')
    const user = settings.username?.replace(/[^a-zA-Z0-9._@-]+/g, '-') || 'user'
    return [
      `AWS_CONFIG_FILE=./${user}.exports.awsconfig`, 'AWS_SHARED_CREDENTIALS_FILE=/dev/null',
      `DATALAB_S3_SIGNING_ID=${shellQuote(settings.signingId)}`,
      ...command, '--profile', 'datalab-exports',
    ].join(' ')
  }
  if (!settings.accessKeyId || !settings.secretAccessKey) throw new Error('S3 bucket credentials are not available.')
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

export function awsConfigDownload(workspaceName: string, connection: Connection): { filename: string; data: string; mimeType: string } {
  const settings = bucketConnectionSettings(connection)
  if (!settings) throw new Error('S3 bucket credentials are not available.')
  httpsUrl(settings.endpoint)
  const filename = workspaceName.replace(/[^a-zA-Z0-9._-]/g, '-') + '.awsconfig'
  const profileSettings = settings.region ? [configLine('region', settings.region)] : []
  profileSettings.push(configLine('aws_access_key_id', settings.accessKeyId), configLine('aws_secret_access_key', settings.secretAccessKey))
  if (settings.sessionToken) profileSettings.push(configLine('aws_session_token', settings.sessionToken))
  const config = configTemplate.replace(/\{\{(endpoint|profileSettings)\}\}/g,
    (_match, field: string) => field === 'endpoint' ? settings.endpoint : profileSettings.join('\n'))
  return { filename, data: config, mimeType: 'text/plain;charset=utf-8' }
}
