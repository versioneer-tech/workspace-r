import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import test from 'node:test'
import vm from 'node:vm'
import { compileScript, parse } from '@vue/compiler-sfc'
import { escapeHtml } from '@vue/shared'
import ts from 'typescript'
import { createSSRApp, defineComponent, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { parse as parseYaml } from 'yaml'
// @ts-expect-error Node needs the TypeScript file extension.
import { formatKubeconfig } from '../src/services/formatKubeconfig.ts'

const source = '# Synthetic helper <source>\nif True:\n    print("ready")\n\n    print("done")'

function kubeconfig(source: string, tokenOnly: boolean, tokenFile?: string) {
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
            ...(tokenOnly ? ['--token-only'] : []),
            ...(tokenFile ? ['--access-token-file', tokenFile] : []),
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
      const original = kubeconfig(source + ending, tokenOnly, tokenOnly ? './task-token' : undefined)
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

test('the preview, clipboard, download and kubectl command use the selected profile', async () => {
  const require = createRequire(import.meta.url)
  function loadComponent(filename: string, imports: Record<string, unknown>) {
    const { descriptor } = parse(readFileSync(new URL(`../src/components/${filename}`, import.meta.url), 'utf8'))
    const compiled = compileScript(descriptor, { id: filename, inlineTemplate: true }).content
    const output = ts.transpileModule(compiled, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText
    const exports: Record<string, any> = {}
    vm.runInNewContext(output, { exports, require: (name: string) => imports[name] ?? require(name) })
    return exports.default
  }
  const downloads: { name: string; text: string }[] = []
  const clipboard: string[] = []
  const quasar = {
    useQuasar: () => ({ notify: () => {} }),
    copyToClipboard: (text: string) => clipboard.push(text),
    exportFile: (name: string, text: string) => {
      downloads.push({ name, text })
      return true
    },
  }
  const credentials = loadComponent('CredentialValues.vue', {
    '@/services/formatKubeconfig': { formatKubeconfig },
    quasar,
  })
  const list = loadComponent('ConnectionList.vue', {
    '@/components/CredentialValues.vue': { default: credentials },
    '@/components/VClusterEndpoint.vue': { default: loadComponent('VClusterEndpoint.vue', { quasar }) },
  })
  for (const [group, tokenOnly] of [['cluster-admin', false], ['demo', true]] as const) {
    const payload = JSON.stringify(kubeconfig(source + '\n', tokenOnly))
    const app = createSSRApp(list, {
      workspaceName: 'ws-example',
      connections: [{ name: `vclusters.vc0.${group}`, type: 'vcluster', ready: true, instance: 'vc0', group,
        endpoint: 'https://vc.example.org/.vc0', credentials: { kubeconfig: payload } }],
    })
    for (const tag of ['q-list', 'q-item', 'q-item-section', 'q-expansion-item', 'q-badge', 'q-input', 'q-tooltip']) {
      app.component(tag, defineComponent({ setup: (_props, { slots }) => () => h('div', slots.default?.()) }))
    }
    const actions = new Map<string, () => void | Promise<void>>()
    app.component('q-btn', (props: { label?: string; 'aria-label'?: string; onClick: () => void | Promise<void> }) => {
      const label = props.label ?? props['aria-label']
      if (label) actions.set(label, props.onClick)
      return null
    })
    const html = await renderToString(app)
    const download = actions.get('Download kubeconfig')
    const copyKubeconfig = actions.get('Copy kubeconfig')
    const copyCommand = actions.get('Copy kubectl command')
    assert.ok(download)
    assert.ok(copyKubeconfig)
    assert.ok(copyCommand)
    await download()
    await copyKubeconfig()

    const expected = formatKubeconfig(payload)
    assert.ok(html.includes(`<pre>${escapeHtml(expected)}</pre>`))
    assert.equal(html.includes('https://workspace-r.versioneer.at/latest/workspace-tokens/#agent-access'), tokenOnly)
    assert.equal(html.includes(`<code>ws-example:vclusters_vc0_${group}</code>`), tokenOnly)
    const filename = `ws-example.${group}.vc0.kubeconfig`
    assert.deepEqual(downloads.pop(), { name: filename, text: expected })
    assert.equal(clipboard.pop(), expected)
    await copyCommand()
    const tokenFile = tokenOnly ? 'DATALAB_ACCESS_TOKEN_FILE="/path/to/profile.token" ' : ''
    assert.equal(clipboard.pop(), `${tokenFile}kubectl --kubeconfig ./${filename} get pods`)
  }
})
