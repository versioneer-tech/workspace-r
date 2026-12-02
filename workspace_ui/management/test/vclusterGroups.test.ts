import assert from 'node:assert/strict'
import test from 'node:test'
// @ts-expect-error Node needs the TypeScript file extension.
import { namespaceError, profileNameError } from '../src/services/vclusterGroups.ts'

test('accepts workload namespaces and rejects Kubernetes system namespaces', () => {
  assert.equal(namespaceError('analysis-2'), '')
  for (const name of ['default', 'kube-system', 'kubefoo', 'bad_name']) {
    assert.notEqual(namespaceError(name), '', name)
  }
})

test('reserves cluster-admin and prevents duplicate access profile names', () => {
  assert.notEqual(profileNameError('cluster-admin'), '')
  assert.notEqual(profileNameError('bad_name'), '')
  assert.notEqual(profileNameError('namespace-demo', ['namespace-demo']), '')
  assert.equal(profileNameError('namespace-demo', ['analysis']), '')
})
