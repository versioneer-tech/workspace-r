import assert from 'node:assert/strict'
import test from 'node:test'
import axios from 'axios'
// @ts-expect-error Node needs the TypeScript file extension.
import { getWorkspaceForManagement } from '../src/services/api.ts'

test('management requests declarations without resolving credentials', async (context) => {
  const workspace = { name: 'ws-alice', datalab: { vclusters: [{ name: 'vc0', groups: [] }] } }
  const request = context.mock.method(axios, 'get', async () => ({ data: workspace }))
  assert.deepEqual(await getWorkspaceForManagement('ws-alice'), workspace)
  assert.deepEqual(request.mock.calls[0]?.arguments, ['/workspaces/ws-alice', {
    params: { view: 'management', resolve_connections: 'none' },
    headers: { Accept: 'application/json' },
  }])
})
