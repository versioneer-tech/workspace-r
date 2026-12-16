import assert from 'node:assert/strict'
import test from 'node:test'

// @ts-expect-error Node needs the TypeScript file extension.
import { availableManagementTabs } from '../src/services/workspaceTabs.ts'

const permissions = ['VIEW_MEMBERS', 'VIEW_BUCKETS', 'VIEW_STORES', 'VIEW_VCLUSTERS', 'VIEW_VOLUMES'] as const
const vclusters = [{ name: 'vc0', groups: [] }]

test('shows only the tabs supported by workspace resources', () => {
  assert.deepEqual(availableManagementTabs(permissions, false, true, ['database'], vclusters), ['members', 'stores', 'volumes', 'vclusters'])
  assert.deepEqual(availableManagementTabs(permissions, true, false, [], vclusters), ['buckets', 'bucketRequests'])
  assert.deepEqual(availableManagementTabs(permissions, false, false, [], []), [])
})

test('requires permissions and available store types', () => {
  assert.deepEqual(availableManagementTabs([], true, true, ['database'], vclusters), [])
  assert.deepEqual(availableManagementTabs(permissions, true, true, [], vclusters), ['members', 'buckets', 'bucketRequests', 'volumes', 'vclusters'])
})

test('shows the virtual cluster tab for any configured instance', () => {
  assert.equal(availableManagementTabs(permissions, false, true, [], []).includes('vclusters'), false)
  assert.equal(availableManagementTabs(permissions, false, true, [], [{ name: 'vc1', groups: [] }]).includes('vclusters'), true)
  assert.equal(availableManagementTabs(permissions, false, true, [], vclusters).includes('vclusters'), true)
})

test('shows an empty Volumes tab when the Datalab and volume permission are available', () => {
  assert.deepEqual(availableManagementTabs(['VIEW_VOLUMES'], false, true, [], []), ['volumes'])
  assert.deepEqual(availableManagementTabs(['VIEW_VOLUMES'], false, false, [], []), [])
})

test('export management is available without storage or existing exports and requires permission', () => {
  assert.deepEqual(availableManagementTabs(['VIEW_EXPORTS'], false, true, [], []), ['exports'])
  assert.deepEqual(availableManagementTabs(['VIEW_EXPORTS'], true, false, [], []), [])
  assert.deepEqual(availableManagementTabs([], false, true, [], []), [])
})
