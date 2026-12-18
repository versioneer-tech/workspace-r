import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import test from 'node:test'
import vm from 'node:vm'
import { compileScript, parse } from '@vue/compiler-sfc'
import { escapeHtml } from '@vue/shared'
import ts from 'typescript'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { parse as parseYaml } from 'yaml'
// @ts-expect-error Node needs the TypeScript file extension.
import { formatKubeconfig } from '../src/services/formatKubeconfig.ts'

const source = '# Synthetic helper <source>\nif True:\n    print("ready")\n\n    print("done")'

function kubeconfig(source: string, tokenOnly: boolean) {
  const identity = tokenOnly ? 'demo' : 'cluster-admin'
  return {
    apiVersion: 'v1',
    kind: 'Config',
    clusters: [{ name: 'on', cluster: { server: 'https://vc.example.org', 'certificate-authority-data': 'Y2E=' } }],
    contexts: [{ name: 'yes', context: { cluster: 'on', user: identity, namespace: '0123' } }],
    'current-context': 'yes',
    users: [{
      name: identity,
      user: {
        exec: {
          apiVersion: 'client.authentication.k8s.io/v1',
          command: 'python3',
          interactiveMode: tokenOnly ? 'Never' : 'IfAvailable',
          args: [
            '-c',
            source,
            '--issuer',
            'https://identity.example.org/realms/workspaces',
            '--client-id',
            'ws-example',
            '--scope',
            'ws-example:vclusters_vc0_' + identity,
            ...(tokenOnly ? ['--token-only', '--access-token-file', './task-token'] : []),
          ],
        },
      },
    }],
    extensions: [{
      name: 'test-strings',
      extension: { '<<': 'no', date: '2026-01-02', octal: '0o123', unicode: 'a\u0085b\u2028c\u2029d\ufeffe' },
    }],
  }
}

test('formats interactive and token-only kubeconfigs without changing fields or arguments', () => {
  for (const tokenOnly of [false, true]) {
    for (const [ending, indicator] of [['', '|-'], ['\n', '|'], ['\n\n', '|+']]) {
      const original = kubeconfig(source + ending, tokenOnly)
      const formatted = formatKubeconfig(JSON.stringify(original))

      assert.equal(formatted.split('\n').find((line) => line.trimStart().startsWith('- |'))?.trim(), '- ' + indicator)
      assert.deepEqual(parseYaml(formatted, { schema: 'yaml-1.1' }), original)
    }
  }
})

test('passes existing YAML and unrecognized payloads through unchanged', () => {
  for (const original of ['# existing YAML\nkind: Config\napiVersion: v1\n', '{"kind":"Other"}\n', 'custom payload\n', '']) {
    assert.equal(formatKubeconfig(original), original)
  }
})

test('the preview and download use the same formatted kubeconfig', async () => {
  const { descriptor } = parse(readFileSync(new URL('../src/components/CredentialValues.vue', import.meta.url), 'utf8'))
  const compiled = compileScript(descriptor, { id: 'CredentialValues', inlineTemplate: true }).content
  const output = ts.transpileModule(compiled, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText
  const require = createRequire(import.meta.url)
  const exports: Record<string, any> = {}
  const downloads: { name: string; text: string }[] = []
  const imports: Record<string, unknown> = {
    '@/services/formatKubeconfig': { formatKubeconfig },
    quasar: {
      useQuasar: () => ({ notify: () => {} }),
      exportFile: (name: string, text: string) => {
        downloads.push({ name, text })
        return true
      },
    },
  }
  vm.runInNewContext(output, { exports, require: (name: string) => imports[name] ?? require(name) })

  const payload = JSON.stringify(kubeconfig(source + '\n', false))
  const downloadName = 'ws-example-vcluster-cluster-admin.kubeconfig'
  const app = createSSRApp(exports.default, { credentials: { kubeconfig: payload }, downloadName })
  app.component('q-input', () => null)
  app.component('q-tooltip', () => null)
  const actions = new Map<string, () => void | Promise<void>>()
  app.component('q-btn', (props: { label: string; onClick: () => void | Promise<void> }) => {
    actions.set(props.label, props.onClick)
    return null
  })
  const html = await renderToString(app)
  const download = actions.get('Download kubeconfig')
  assert.equal(actions.has('Copy kubeconfig'), false)
  assert.ok(download)
  await download()

  const expected = formatKubeconfig(payload)
  assert.ok(html.includes(`<pre>${escapeHtml(expected)}</pre>`))
  assert.deepEqual(downloads, [{ name: downloadName, text: expected }])
})
