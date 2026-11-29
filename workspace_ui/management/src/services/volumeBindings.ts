import type { Volume } from '../models/models'

export function volumeBindingLabel(volume: Volume): string {
  const location = volume.binding
  const target = location ? `${location.instance}: ${location.target.namespace}/${location.target.name}` : ''
  if (volume.binding_state === 'bound') return `Configured for ${target}`
  if (volume.binding_state === 'removing') return `Removing ${target}`
  if (volume.binding_state === 'available') return 'Available'
  if (location) return `${target} — ${volume.binding_message ?? 'Cleanup cannot be verified'}`
  return volume.binding_message ?? 'Waiting for binding availability'
}

export function volumeBindingOptions(volumes: readonly Volume[]) {
  return volumes.map(volume => ({
    value: volume.name,
    label: `${volume.name} — ${volumeBindingLabel(volume)}`,
    disable: volume.binding_state !== 'available',
  }))
}

export function volumeTargetError(value: string): string {
  return value.length <= 63 && /^[a-z]([a-z0-9-]*[a-z0-9])?$/.test(value)
    ? ''
    : 'Use 1-63 lowercase letters, digits, or hyphens; start with a letter and end with a letter or digit.'
}

export function volumeNamespaceError(value: string): string {
  return volumeTargetError(value) || (value.startsWith('kube-') ? 'Use a workload namespace.' : '')
}
