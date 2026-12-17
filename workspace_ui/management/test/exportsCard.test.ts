import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import test from 'node:test'
import vm from 'node:vm'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import { createSSRApp, defineComponent, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import type { S3Export } from '../src/models/models'

const require = createRequire(import.meta.url)
function loadComponent(filename: string, imports: Record<string, unknown> = {}) {
  const { descriptor } = parse(readFileSync(new URL(`../src/components/${filename}`, import.meta.url), 'utf8'))
  const compiled = compileScript(descriptor, { id: filename, inlineTemplate: true }).content
  const output = ts.transpileModule(compiled, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText
  const exports: Record<string, any> = {}
  vm.runInNewContext(output, { exports, require: (name: string) => imports[name] ?? require(name) })
  return exports.default
}
const s3Actions = loadComponent('S3CommandButton.vue', { quasar: { useQuasar: () => ({}) }, '@/services/awsCli': {} })
const exportsCard = loadComponent('ExportsCard.vue', { '@/components/S3CommandButton.vue': { default: s3Actions } })

interface Action {
  label: string
  disable: boolean
  href?: string
}

async function exportActions({ clientReady = true, ...fields }: Partial<S3Export> & { clientReady?: boolean }) {
  const entry = { name: 'imagery', public: false, ready: true, state: 'ready', ...fields }
  const oauth2 = [{ name: 'test-workspace', ready: clientReady, issuer_url: 'https://iam.example.org' }]
  const app = createSSRApp(exportsCard, { exports: [entry], workspaceName: 'test-workspace', oauth2 })
  const actions = new Map<string, Action>()
  app.component('q-btn', (props: Action) => {
    actions.set(props.label, props)
    return null
  })
  for (const tag of ['q-card', 'q-card-section', 'q-space', 'q-badge', 'q-separator', 'q-list', 'q-item', 'q-item-section']) {
    app.component(tag, defineComponent({
      setup(_props, { slots }) {
        return () => h('div', slots.default?.())
      },
    }))
  }
  await renderToString(app)
  return actions
}

test('the STAC action opens the published catalog when ready', async () => {
  const share = 'https://data.example.org/imagery/'
  const catalog = share + 'catalog.json'
  for (const fields of [{}, { http: { ready: true, share_url: share } }, { http: { ready: true, catalog_url: '' } }]) {
    assert.equal((await exportActions(fields)).has('STAC catalog'), false)
  }
  for (const ready of [false, true]) {
    const actions = await exportActions({ http: { ready, share_url: share, catalog_url: catalog } })
    assert.equal(actions.get('Browse files')?.href, share)
    assert.equal(actions.get('STAC catalog')?.href, catalog)
    assert.equal(actions.get('STAC catalog')?.disable, !ready)
  }
})

const s3 = { ready: true, endpoint_url: 'https://data.example.org', bucket: 'imagery' }
const signed = { ...s3, signing_id: 'test-signing-id' }

test('public exports can be copied or downloaded without a ready OAuth2 client', async () => {
  const actions = await exportActions({ public: true, s3, clientReady: false })
  assert.equal(actions.get('Copy AWS CLI command')?.disable, false)
  assert.equal(actions.get('Download AWS config')?.disable, false)
})

test('private exports offer only a config download', async () => {
  const actions = await exportActions({ s3: signed })
  assert.equal(actions.has('Copy AWS CLI command'), false)
  assert.equal(actions.get('Download AWS config')?.disable, false)
})

test('private downloads wait for S3, a signing ID, and the workspace OAuth2 client', async () => {
  for (const fields of [{ s3: { ...signed, ready: false } }, { s3 }, { s3: signed, clientReady: false }]) {
    const actions = await exportActions(fields)
    assert.equal(actions.has('Copy AWS CLI command'), false)
    assert.equal(actions.get('Download AWS config')?.disable, true)
  }
})
