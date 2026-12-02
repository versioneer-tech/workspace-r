import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import test from 'node:test'
import vm from 'node:vm'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import { createRenderer, defineComponent, h, nextTick } from 'vue'

const require = createRequire(import.meta.url)

type Element = {
  tag: string
  props: Record<string, any>
  children: Element[]
  parent?: Element
  text?: string
}

function mountTab(file: string, props: Record<string, unknown>, canManage = true) {
  const requests: { method: string; args: any[] }[] = []
  const notifications: any[] = []
  let rejectSave = false
  const api = Object.fromEntries(['saveMembers', 'saveBuckets', 'saveStores'].map(method => [method, async (...args: any[]) => {
    requests.push({ method, args })
    if (rejectSave) throw new Error('Save failed')
  }]))
  const modules: Record<string, any> = {
    quasar: { useQuasar: () => ({ notify: (message: any) => notifications.push(message) }) },
    '@/services/api': api,
    '@/stores/userStore': { useUserStore: () => ({ canManageMembers: canManage, canManageBuckets: canManage, canManageStores: canManage }) },
  }
  function evaluate(source: string) {
    const output = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText
    const exports = {}
    vm.runInNewContext(output, { exports, crypto, require: loadModule })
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
  const app = renderer.createApp(component, props)
  for (const tag of ['q-space', 'q-btn', 'q-icon', 'q-table', 'q-input', 'q-select', 'q-toggle', 'q-checkbox', 'q-card',
    'q-form', 'q-card-section', 'q-card-actions', 'q-dialog', 'q-banner', 'q-separator', 'q-tooltip', 'q-td', 'q-chip', 'q-btn-toggle', 'q-badge']) {
    app.component(tag, defineComponent({
      inheritAttrs: false,
      setup(_props, { attrs, slots }) {
        return () => tag === 'q-dialog' && !attrs.modelValue ? null : h(tag, attrs, slots.default?.())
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
    find, requests, notifications,
    failSave: (fail: boolean) => { rejectSave = fail },
    click: async (label: string) => { const button = find('q-btn', label); assert.ok(button); if (!button.props.disable) button.props.onClick?.(); await nextTick() },
    input: async (label: string, value: unknown, tag = 'q-input') => {
      const input = find(tag, label); assert.ok(input); input.props['onUpdate:modelValue'](value); await nextTick()
    },
    submit: async () => { const form = find('q-form'); assert.ok(form); await form.props.onSubmit(); await nextTick() },
    unmount: () => app.unmount(),
  }
}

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
