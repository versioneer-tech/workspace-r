import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'

const shell = readFileSync(new URL('../../luigi-shell/ui.html', import.meta.url), 'utf8')

interface BrowserData { enabled: boolean; ready: boolean; read_only?: boolean; url?: string }
interface NavNode { label: string; externalLink?: { url: string; sameWindow?: boolean }; onNodeActivation?: () => boolean }
const awsExportConfigUrl = '/workspaces/datalab-exports.config'

async function openShell(permissions: string[], query = '', loadFails = false, overview?: object, data?: BrowserData, logoutUrl = '') {
  const workspace = { name: 'ws-alice', user: { name: 'alice', permissions }, datalab: { connections: [], oauth2: [], data } }
  const resolved = {
    ...workspace,
    datalab: {
      ...workspace.datalab,
      connections: [{ group: 'administrators', role: 'cluster-admin', credentials: { kubeconfig: 'test-config' } }],
      oauth2: [{ name: 'ws-alice', type: 'client', ready: true, issuer_url: 'https://iam.example.org' }],
    },
  }
  const source = shell
    .replace('{{ overview_data | default("") | safe }}', overview ? Buffer.from(JSON.stringify(overview)).toString('base64') : '')
    .replace('{{ workspace_data | safe }}', Buffer.from(JSON.stringify(workspace)).toString('base64'))
    .replace('{{ endpoints_data | safe }}', Buffer.from('[]').toString('base64'))
    .replace('{{ frontend_url | safe }}', '/ui/management')
    .replace("{{ aws_export_config_url | default('') | tojson }}", JSON.stringify(awsExportConfigUrl))
    .replace("{{ logout_url | default('') | tojson }}", JSON.stringify(logoutUrl))
    .match(/<script>([\s\S]+)<\/script>/)?.[1]
  assert.ok(source)
  const requests: { url: URL; options: { headers: { Accept: string }; cache: string } }[] = []
  const body = { textContent: '' }
  let context: typeof workspace | undefined
  let sandboxRules: string[] = []
  let overviewContext: unknown
  let viewUrl = ''
  let children: NavNode[] = []
  let profileItems: NavNode[] = []
  await vm.runInNewContext(source, {
    URL,
    atob,
    document: { body },
    window: { location: { href: `https://workspace.example.org/workspaces/ws-alice${query}` } },
    fetch: async (url: URL, options: { headers: { Accept: string }; cache: string }) => {
      requests.push({ url, options })
      return { ok: !loadFails, json: async () => resolved }
    },
    Luigi: {
      setConfig: (config: {
        navigation: {
          nodes: () => { viewUrl: string; children?: NavNode[]; context: { workspace?: typeof workspace; workspaceOverview?: unknown } }[]
          profile: { items: NavNode[] }
        }
        settings: { customSandboxRules?: string[] }
      }) => {
        const node = config.navigation.nodes()[0]
        context = node?.context.workspace
        overviewContext = node?.context.workspaceOverview
        viewUrl = node?.viewUrl ?? ''
        children = node?.children ?? []
        profileItems = config.navigation.profile.items
        sandboxRules = config.settings.customSandboxRules ?? []
      },
    },
  })
  return { requests, context, overviewContext, viewUrl, sandboxRules, children, profileItems, message: body.textContent }
}

test('data browsing opens only a ready, enabled, safe published address', async () => {
  const ready = await openShell([], '', false, undefined, { enabled: true, ready: true, url: 'https://data.example.org/' })
  assert.equal(ready.children.find(node => node.label === 'Data Browsing')?.externalLink?.url, 'https://data.example.org/')
  for (const data of [
    { enabled: true, ready: false, url: 'https://data.example.org/' },
    { enabled: true, ready: true },
    { enabled: true, ready: true, url: 'javascript:bad' },
    { enabled: true, ready: true, url: 'https://user:password@data.example.org/' },
  ]) {
    const result = await openShell([], '', false, undefined, data)
    const node = result.children.find(node => node.label === 'Data Browsing')
    assert.ok(node)
    assert.equal(node.externalLink, undefined)
    assert.equal(node.onNodeActivation?.(), false)
  }
  const disabled = await openShell([], '', false, undefined, { enabled: false, ready: true, url: 'https://data.example.org/' })
  assert.equal(disabled.children.some(node => node.label === 'Data Browsing'), false)
})

const humanPermissions = ['VIEW_CONNECTION_CREDENTIALS']

test('export management navigation requires an administration permission', async () => {
  for (const { permissions, visible } of [
    { permissions: ['MANAGE_EXPORTS'], visible: true },
    { permissions: ['VIEW_EXPORTS'], visible: false },
  ]) {
    const result = await openShell(permissions)
    assert.equal(result.children.some(node => node.label === 'Management'), visible)
  }
})

test('dashboard loads service credentials and public client metadata', async () => {
  const { requests, context } = await openShell(humanPermissions)
  assert.equal(requests.length, 1)
  assert.equal(requests[0]?.url.searchParams.get('resolve_connections'), '*')
  assert.equal(requests[0]?.options.headers.Accept, 'application/json')
  assert.equal(requests[0]?.options.cache, 'no-store')
  assert.equal(context?.datalab.connections.length, 1)
  assert.equal(context?.datalab.oauth2.length, 1)
  assert.equal(requests[0]?.url.searchParams.has('resolve_oauth2'), false)
})

test('workspace members request OAuth2 secrets separately and preserve explicit selections', async () => {
  const permissions = [...humanPermissions, 'VIEW_OAUTH2_CREDENTIALS']
  const { requests } = await openShell(permissions)
  assert.equal(requests.length, 1)
  assert.equal(requests[0]?.url.searchParams.get('resolve_oauth2'), '*')
  const explicit = await openShell(permissions, '?resolve_oauth2=none')
  assert.equal(explicit.requests[0]?.url.searchParams.get('resolve_oauth2'), 'none')
})

test('hosted and demo dashboards permit kubeconfig downloads from the iframe', async () => {
  const { sandboxRules } = await openShell(humanPermissions)
  assert.ok(sandboxRules.includes('allow-downloads'))

  const standaloneScript = readFileSync(new URL('../../luigi-shell/standalone/index.html', import.meta.url), 'utf8')
    .match(/<script type="module">([\s\S]+)<\/script>/)?.[1]
  assert.ok(standaloneScript)
  const standalone = standaloneScript.replace(/import .* from .*;/, '')
  let demoRules: string[] = []
  vm.runInNewContext(standalone, {
    workspace: { name: 'ws-alice', user: { name: 'alice', permissions: [] } },
    endpointsData: [],
    Luigi: {
      setConfig: (config: { settings: { customSandboxRules?: string[] } }) => {
        demoRules = config.settings.customSandboxRules ?? []
      },
    },
  })
  assert.ok(demoRules.includes('allow-downloads'))
})

test('dashboard does not request secrets without resolution permissions', async () => {
  const { requests, context } = await openShell([])
  assert.equal(requests.length, 0)
  assert.equal(context?.datalab.connections.length, 0)
})

for (const value of ['none', 's3:primary&resolve_connections=postgres:pg0']) {
  test(`UI preserves an explicit resolve_connections=${value} request`, async () => {
    const { requests } = await openShell(humanPermissions, `?resolve_connections=${value}`)
    assert.equal(requests.length, 0)
  })
}

test('dashboard stops when credential loading fails', async () => {
  const { requests, context, message } = await openShell(humanPermissions, '', true)
  assert.equal(requests.length, 1)
  assert.equal(context, undefined)
  assert.equal(message, 'Could not load workspace details. Reload the page to try again.')
})

test('the overview opens the Quasar list without workspace or credential requests', async () => {
  const overview = { username: 'alice', is_admin: true, workspaces: [] }
  const page = await openShell([], '', false, overview)
  assert.equal(page.requests.length, 0)
  assert.equal(page.context, undefined)
  assert.equal(page.message, '')
  assert.equal(page.viewUrl, '/ui/management#/workspaces')
  assert.ok(page.sandboxRules.includes('allow-top-navigation-by-user-activation'))
  assert.equal(JSON.stringify(page.overviewContext), JSON.stringify(overview))
})

test('the overview and workspace profile menus link to the same AWS config', async () => {
  const overview = await openShell([], '', false, { username: 'alice', workspaces: [] })
  const workspace = await openShell([])
  for (const page of [overview, workspace]) {
    assert.equal(page.profileItems[0]?.externalLink?.url, awsExportConfigUrl)
  }
})

test('the profile menu opens the configured gateway logout in the current window', async () => {
  const logoutUrl = '/oauth2/sign_out?rd=%2F'
  const overview = { username: 'alice', workspaces: [] }
  for (const context of [undefined, overview]) {
    const configured = await openShell([], '', false, context, undefined, logoutUrl)
    const logout = configured.profileItems.find(item => item.label === 'Log out')
    assert.ok(logout?.externalLink)
    assert.equal(logout.externalLink.url, logoutUrl)
    assert.equal(logout.externalLink.sameWindow, true)
  }
  const unconfigured = await openShell([])
  assert.equal(unconfigured.profileItems.some(item => item.label === 'Log out'), false)
})
