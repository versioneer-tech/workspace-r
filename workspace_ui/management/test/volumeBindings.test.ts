import assert from 'node:assert/strict'
import test from 'node:test'
// @ts-expect-error Node needs the TypeScript file extension.
import { volumeBindingLabel, volumeBindingOptions, volumeNamespaceError, volumeTargetError } from '../src/services/volumeBindings.ts'
import type { Volume } from '../src/models/models'

test('only confirmed available volumes can be selected', () => {
  const states = ['available', 'bound', 'removing', 'pending', 'unavailable'] as const
  const volumes: Volume[] = states.map(state => ({ name: state, binding_state: state }))
  const options = volumeBindingOptions(volumes)
  assert.deepEqual(options.map(option => option.disable), [false, true, true, true, true])
  assert.deepEqual(options.map(option => option.value), states)
})

test('shows the cluster and target while a volume is configured or being removed', () => {
  const volume: Volume = { name: 'data', binding_state: 'bound', binding: { instance: 'vc1', target: { namespace: 'apps', name: 'files' } } }
  assert.equal(volumeBindingLabel(volume), 'Configured for vc1: apps/files')
  assert.equal(volumeBindingLabel({ ...volume, binding_state: 'removing' }), 'Removing vc1: apps/files')
  assert.match(volumeBindingLabel({ ...volume, binding_state: 'unavailable', binding_message: 'Read access missing' }), /vc1: apps\/files.*Read access missing/)
})

test('validates target names and reserves Kubernetes system namespaces', () => {
  assert.equal(volumeNamespaceError('applications'), '')
  assert.equal(volumeNamespaceError('default'), '')
  assert.notEqual(volumeNamespaceError('kube-system'), '')
  for (const value of ['', 'bad_name', '1files', 'a'.repeat(64)]) assert.notEqual(volumeTargetError(value), '')
  assert.equal(volumeTargetError('a'.repeat(63)), '')
})
