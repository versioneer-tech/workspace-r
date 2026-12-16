import type { Connection } from '../models/models'
import privateExportTemplate from './templates/private_export.py?raw'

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

export function awsCliCommand(settings: S3CommandOptions): string {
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
  if (!settings.signingId || !settings.issuer || !settings.clientId || !settings.exportName) {
    throw new Error('Private export login metadata is not available.')
  }
  const script = privateExportTemplate.replace(
    'settings: dict[str, Any] = {}',
    () => `settings: dict[str, Any] = json.loads(${JSON.stringify(JSON.stringify(settings))})`,
  )
  return `python3 - <<'WORKSPACE_S3'\n${script}WORKSPACE_S3\n`
}
