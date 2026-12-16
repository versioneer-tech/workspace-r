import type { ExportCreate } from '../models/models'

const reservedNames = new Set(['api', 'oauth2', 'static', 'health', 'metrics', 'ping', 'ready', 'login', 'share', 'shares', 'files', 'settings'])

export function exportNameError(value: string, names: readonly string[]): string {
  if (!/^[a-z][a-z0-9-]{1,38}[a-z0-9]$/.test(value) || reservedNames.has(value)) {
    return 'Use a non-reserved name of 3–40 lowercase letters, digits, or hyphens, starting with a letter.'
  }
  return names.includes(value) ? 'This export name already exists or is still being removed.' : ''
}

export function exportSourceError(source: ExportCreate['source']): string {
  if (!/^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$/.test(source.bucket)
    || source.bucket.includes('..') || /^[0-9]+(?:\.[0-9]+){3}$/.test(source.bucket)) return 'Enter a valid source bucket name.'
  const prefix = source.prefix
  if (new TextEncoder().encode(prefix).length > 1024 || prefix.includes('\\')
    || Array.from(prefix).some(char => char.charCodeAt(0) < 32 || char.charCodeAt(0) === 127)
    || prefix.startsWith('/') || (prefix && !prefix.endsWith('/')) || prefix.includes('//')
    || prefix.split('/').some(part => part === '.' || part === '..')) {
    return 'Use an empty prefix or a relative path ending in /, without empty or dot segments.'
  }
  return ''
}
