import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import test from 'node:test'
import vm from 'node:vm'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import { createRenderer, defineComponent, h, nextTick } from 'vue'
// @ts-expect-error Node needs the TypeScript file extension.
import * as vclusterGroups from '../src/services/vclusterGroups.ts'

const require = createRequire(import.meta.url)

type Element = {
  tag: string
  props: Record<string, any>
  children: Element[]
  parent?: Element
  text?: string
}

function mountTab(file: string, props: Record<string, unknown>, canManage = true, permissions?: string[]) {
  const requests: { method: string; args: any[] }[] = []
  const notifications: any[] = []
  let rejectSave = false
  const updates: any[] = []
  const methods = ['saveMembers', 'saveBuckets', 'saveStores', 'createExport', 'removeExport', 'removeVClusterGroup']
  const api = Object.fromEntries(methods.map(method => [method, async (...args: any[]) => {
    requests.push({ method, args })
    if (rejectSave) throw new Error('Save failed')
    if (method === 'createExport') return { ...args[1], ready: false, state: 'preparing' }
  }]))
  const modules: Record<string, any> = {
    quasar: { useQuasar: () => ({ notify: (message: any) => notifications.push(message) }) },
    '@/components/VolumeBindings.vue': { default: defineComponent({ render: () => null }) },
    '@/services/api': api,
    '@/services/vclusterGroups': vclusterGroups,
    '@/stores/userStore': { useUserStore: () => ({ canManageMembers: canManage, canManageBuckets: canManage, canManageStores: canManage,
      hasPermission: (permission: string) => permissions?.includes(permission) ?? canManage }) },
  }
  function evaluate(source: string) {
    const output = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText
    const exports = {}
    vm.runInNewContext(output, { exports, crypto, TextEncoder, require: loadModule })
    return exports as any
  }
  function loadModule(name: string): any {
    if (name in modules) return modules[name]
    if (name.startsWith('@/')) return evaluate(readFileSync(new URL(`../src/${name.slice(2)}.ts`, import.meta.url), 'utf8'))
    return require(name)
  }
  const { descriptor } = parse(readFileSync(new URL(`../src/components/${file}.vue`, import.meta.url), 'utf8'))
  const component = evaluate(compileScript(descriptor, { id: file, inlineTemplate: true }).content).default
  const renderer = createRenderer<Element, Element>({
    createElement: tag => ({ tag, props: {}, children: [] }),
    createText: text => ({ tag: '#text', props: {}, children: [], text }),
    createComment: () => ({ tag: '#comment', props: {}, children: [] }),
    setText: (node, text) => { node.text = text },
    setElementText: (node, text) => { node.text = text; node.children = [] },
    parentNode: node => node.parent ?? null,
    nextSibling: node => node.parent?.children[node.parent.children.indexOf(node) + 1] ?? null,
    patchProp: (node, key, _previous, value) => { node.props[key] = value },
    insert: (node, parent, anchor) => {
      if (node.parent) node.parent.children = node.parent.children.filter(child => child !== node)
      node.parent = parent
      const index = anchor ? parent.children.indexOf(anchor) : -1
      if (index < 0) parent.children.push(node)
      else parent.children.splice(index, 0, node)
    },
    remove: node => { if (node.parent) node.parent.children = node.parent.children.filter(child => child !== node) },
  })
  const addUpdate = (value: any[]) => updates.push(value)
  const app = renderer.createApp(component, { ...props, 'onUpdate:exports': addUpdate, 'onUpdate:vclusters': addUpdate })
  for (const tag of ['q-space', 'q-btn', 'q-icon', 'q-table', 'q-input', 'q-select', 'q-toggle', 'q-checkbox', 'q-card',
    'q-form', 'q-card-section', 'q-card-actions', 'q-dialog', 'q-banner', 'q-separator', 'q-tooltip', 'q-td', 'q-chip', 'q-btn-toggle', 'q-badge']) {
    app.component(tag, defineComponent({
      inheritAttrs: false,
      setup(_props, { attrs, slots }) {
        return () => tag === 'q-dialog' && !(attrs.modelValue ?? attrs['model-value']) ? null : h(tag, attrs, [
          slots.default?.(),
          ...(tag === 'q-table' ? (attrs.rows as any[]).flatMap(row => slots['body-cell-actions']?.({ row }) ?? []) : []),
        ])
      },
    }))
  }
  app.directive('close-popup', {
    mounted(node: Element) {
      node.props.onClick = () => {
        let parent = node.parent
        while (parent && parent.tag !== 'q-dialog') parent = parent.parent
        parent?.props['onUpdate:modelValue'](false)
      }
    },
  })
  const root: Element = { tag: 'root', props: {}, children: [] }
  app.mount(root)
  function find(tag: string, label?: string): Element | undefined {
    function search(node: Element): Element | undefined {
      return node.tag === tag && (label === undefined || node.props.label === label || node.children.some(child => child.text?.trim() === label))
        ? node : node.children.map(search).find(Boolean)
    }
    return search(root)
  }
  return {
    find, requests, notifications, updates,
    failSave: (fail: boolean) => { rejectSave = fail },
    click: async (label: string) => {
      const button = find('q-btn', label)
      assert.ok(button)
      if (!button.props.disable) await button.props.onClick?.()
      await nextTick()
    },
    input: async (label: string, value: unknown, tag = 'q-input') => {
      const input = find(tag, label); assert.ok(input); input.props['onUpdate:modelValue'](value); await nextTick()
    },
    submit: async () => { const form = find('q-form'); assert.ok(form); await form.props.onSubmit(); await nextTick() },
    unmount: () => app.unmount(),
  }
}

test('exports validate sources, default to private, and wait for provider status after creation', async () => {
  const ui = mountTab('ExportsTab', { workspaceName: 'ws-alice', exports: [], buckets: [], resourceVersion: '12' })
  try {
    await ui.click('Add export')
    assert.equal(ui.find('q-input', 'Catalog name (optional)')?.props.modelValue, '')
    await ui.input('Export name', 'imagery')
    await ui.input('Source bucket', 'source-data')
    await ui.input('Source prefix (optional)', '../private/')
    await ui.submit()
    assert.equal(ui.requests.length, 0)
    await ui.input('Source prefix (optional)', 'scenes/')
    ui.failSave(true)
    await ui.submit()
    assert.ok(ui.find('q-dialog'))
    assert.equal(ui.find('q-input', 'Export name')?.props.modelValue, 'imagery')
    ui.failSave(false)
    await ui.submit()
    assert.equal(ui.find('q-dialog'), undefined)
    assert.deepEqual(JSON.parse(JSON.stringify(ui.requests.at(-1))), {
      method: 'createExport', args: ['ws-alice', {
        name: 'imagery', public: false, source: { bucket: 'source-data', prefix: 'scenes/' }, catalog_name: '',
      }],
    })
    assert.equal(ui.updates.at(-1)[0].state, 'preparing')
  } finally { ui.unmount() }
})

test('exports submit the selected catalog file and reset it for the next export', async () => {
  const ui = mountTab('ExportsTab', { workspaceName: 'ws-alice', exports: [], buckets: [], resourceVersion: '12' })
  try {
    await ui.click('Add export')
    await ui.input('Export name', 'imagery')
    await ui.input('Source bucket', 'source-data')
    await ui.input('Catalog name (optional)', 'catalogs/imagery.parquet')
    await ui.submit()
    assert.equal(ui.requests[0]?.args[1].catalog_name, 'catalogs/imagery.parquet')
    assert.equal(ui.updates[0][0].catalog_name, 'catalogs/imagery.parquet')
    await ui.click('Add export')
    assert.equal(ui.find('q-input', 'Catalog name (optional)')?.props.modelValue, '')
  } finally { ui.unmount() }
})

test('export removal requires the typed name and sends the version captured when the dialog opens', async () => {
  const props = { workspaceName: 'ws-alice', exports: [{ name: 'imagery', state: 'ready', ready: true, public: false }], buckets: [], resourceVersion: '12' }
  const ui = mountTab('ExportsTab', props)
  try {
    await ui.click('Remove')
    await ui.input('Enter imagery to confirm', 'other')
    assert.equal(ui.find('q-btn', 'Remove export')?.props.disable, true)
    await ui.submit()
    assert.equal(ui.requests.length, 0)
    await ui.input('Enter imagery to confirm', 'imagery')
    await ui.submit()
    assert.deepEqual(JSON.parse(JSON.stringify(ui.requests[0])), { method: 'removeExport', args: ['ws-alice', 'imagery', 'imagery', '12'] })
    assert.equal(ui.updates[0][0].state, 'removing')
    assert.equal(ui.updates[0][0].ready, false)
  } finally { ui.unmount() }
  const denied = mountTab('ExportsTab', props, false, ['VIEW_EXPORTS'])
  try {
    assert.equal(denied.find('q-btn', 'Add export'), undefined)
    assert.equal(denied.find('q-btn', 'Remove'), undefined)
  } finally { denied.unmount() }
})

test('virtual cluster profile removal requires permission and confirmation', async () => {
  const groups = [{ name: 'demo', namespace: 'demo', role: 'view' }, { name: 'analysis', namespace: 'analysis', role: 'edit' }]
  const props = { workspaceName: 'ws-alice', vclusters: [{ name: 'vc0', groups }], volumes: [] }
  const ui = mountTab('VClustersTab', props)
  try {
    await ui.click('Remove')
    assert.ok(ui.find('q-dialog'))
    await ui.click('Cancel')
    assert.equal(ui.requests.length, 0)
    await ui.click('Remove')
    ui.failSave(true)
    await ui.click('Remove access profile')
    assert.ok(ui.find('q-dialog'))
    assert.equal(ui.updates.length, 0)
    ui.failSave(false)
    await ui.click('Remove access profile')
    assert.equal(Boolean(ui.find('q-dialog')), false)
    assert.deepEqual(ui.requests.at(-1), { method: 'removeVClusterGroup', args: ['ws-alice', 'vc0', 'demo'] })
    assert.deepEqual(Array.from(ui.updates[0][0].groups), [groups[1]])
  } finally { ui.unmount() }

  const viewer = mountTab('VClustersTab', props, false, ['VIEW_VCLUSTERS'])
  try {
    assert.equal(viewer.find('q-btn', 'Remove'), undefined)
  } finally { viewer.unmount() }
})

for (const tab of [
  { file: 'MembersTab', button: 'Add Member', field: 'Username', key: 'member', method: 'saveMembers',
    props: { memberships: [{ member: 'owner', role: 'owner' }] } },
  { file: 'BucketsTab', button: 'Add Bucket', field: 'Name', key: 'name', method: 'saveBuckets',
    props: { buckets: [], linkedBuckets: [] } },
  { file: 'StoresTab', button: 'Add Store', field: 'Name', key: 'name', method: 'saveStores',
    props: { stores: [], datalabAvailable: true, availableStoreTypes: ['database', 'cache'] } },
]) {
  test(`${tab.button} validates, cancels, retains failed input, and submits from a dialog`, async () => {
    const ui = mountTab(tab.file, { workspaceName: 'ws-alice', ...tab.props })
    try {
      assert.equal(ui.find('q-dialog'), undefined)
      const initialRows = ui.find('q-table')?.props.rows.length
      await ui.click(tab.button)
      assert.ok(ui.find('q-dialog'))
      await ui.submit()
      assert.equal(ui.requests.length, 0)
      await ui.input(tab.field, 'test-resource')
      await ui.click('Cancel')
      assert.equal(ui.find('q-dialog'), undefined)
      assert.equal(ui.find('q-table')?.props.rows.length, initialRows)
      await ui.click(tab.button)
      assert.equal(ui.find('q-input', tab.field)?.props.modelValue, '')
      await ui.input(tab.field, 'test-resource')
      if (tab.file === 'MembersTab') await ui.input('Role', 'admin', 'q-select')
      if (tab.file === 'BucketsTab') await ui.input('Discoverable', true, 'q-toggle')
      if (tab.file === 'StoresTab') {
        await ui.input('Type', 'cache', 'q-select')
        await ui.input('Size', '1.5Gi')
        await ui.input('Database names / key prefixes', 'first, second')
        await ui.input('Enable scheduled backups', true, 'q-checkbox')
      }
      ui.failSave(true)
      await ui.submit()
      assert.ok(ui.find('q-dialog'))
      assert.equal(ui.find('q-input', tab.field)?.props.modelValue, 'test-resource')
      assert.equal(ui.find('q-table')?.props.rows.length, initialRows)
      assert.equal(ui.notifications.at(-1)?.type, 'negative')
      ui.failSave(false)
      await ui.submit()
      assert.equal(ui.find('q-dialog'), undefined)
      assert.equal(ui.find('q-table')?.props.rows.length, initialRows + 1)
      const request = ui.requests.at(-1)!
      assert.equal(request.method, tab.method)
      assert.equal(request.args[0], 'ws-alice')
      assert.equal(request.args[1].at(-1)[tab.key], 'test-resource')
      const added = request.args[1].at(-1)
      if (tab.file === 'MembersTab') assert.equal(added.role, 'admin')
      if (tab.file === 'BucketsTab') assert.equal(added.discoverable, true)
      if (tab.file === 'StoresTab') {
        assert.equal(added.type, 'cache')
        assert.equal(added.storage, '1.5Gi')
        assert.deepEqual(Array.from(added.names), ['first', 'second'])
        assert.equal(added.backups, true)
      }
      assert.equal(ui.find('q-table')?.props.rows.at(-1).isPending, true)
      await ui.click(tab.button)
      await ui.input(tab.field, 'test-resource')
      await ui.submit()
      assert.equal(ui.requests.length, 2)
    } finally {
      ui.unmount()
    }
  })

  test(`${tab.button} is unavailable without management permission`, async () => {
    const ui = mountTab(tab.file, { workspaceName: 'ws-alice', ...tab.props }, false)
    try {
      await ui.click(tab.button)
      assert.equal(ui.find('q-dialog'), undefined)
      assert.equal(ui.requests.length, 0)
    } finally {
      ui.unmount()
    }
  })
}
