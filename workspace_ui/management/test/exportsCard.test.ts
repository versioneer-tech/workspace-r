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

async function renderExport(http: S3Export['http'], access?: 'private' | 'public') {
  const s3 = access && { ready: true, endpoint_url: 'https://data.example.org', bucket: 'imagery', signing_id: 'test-signing-id' }
  const entry = { name: 'imagery', public: access !== 'private', ready: true, state: 'ready', http, s3 }
  const oauth2 = [{ name: 'test-workspace', ready: true, issuer_url: 'https://iam.example.org' }]
  const app = createSSRApp(exportsCard, { exports: [entry], workspaceName: 'test-workspace', oauth2 })
  for (const tag of ['q-card', 'q-card-section', 'q-space', 'q-badge', 'q-separator', 'q-list', 'q-item', 'q-item-section', 'q-btn']) {
    app.component(tag, defineComponent({
      setup(_props, { attrs, slots }) {
        return () => h('div', attrs, slots.default?.() ?? String(attrs.label ?? ''))
      },
    }))
  }
  return renderToString(app)
}

test('exports render the STAC button only when a catalog URL is published', async () => {
  for (const http of [undefined, { ready: true, share_url: 'https://data.example.org/imagery/' }, { ready: true, catalog_url: '' }]) {
    assert.equal((await renderExport(http)).includes('STAC catalog'), false)
  }
  const catalogUrl = 'https://data.example.org/imagery/catalog.json'
  const html = await renderExport({ ready: true, share_url: 'https://data.example.org/imagery/', catalog_url: catalogUrl })
  assert.ok(html.includes('Browse files'))
  assert.ok(html.includes('STAC catalog'))
  assert.ok(html.includes(`href="${catalogUrl}"`))
})

test('public exports offer command copying and private exports only offer a download', async () => {
  for (const access of ['public', 'private'] as const) {
    const html = await renderExport(undefined, access)
    assert.ok(html.includes('Download AWS config'))
    assert.equal(html.includes('Copy AWS CLI command'), access === 'public')
  }
})
