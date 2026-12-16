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
const { descriptor } = parse(readFileSync(new URL('../src/components/ExportsCard.vue', import.meta.url), 'utf8'))
const compiled = compileScript(descriptor, { id: 'exports-card', inlineTemplate: true }).content
const output = ts.transpileModule(compiled, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText
const exports: Record<string, any> = {}
vm.runInNewContext(output, {
  exports,
  require: (name: string) => name === '@/components/S3CommandButton.vue'
    ? defineComponent({ render: () => null }) : require(name),
})

async function renderExport(http: S3Export['http']) {
  const entry = { name: 'imagery', public: true, ready: true, state: 'ready', ...(http ? { http } : {}) }
  const app = createSSRApp(exports.default, { exports: [entry], workspaceName: 'test-workspace', oauth2: [] })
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
