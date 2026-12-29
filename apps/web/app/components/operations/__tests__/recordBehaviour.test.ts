import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import * as forms from '../../../composables/operations/forms'
import * as navigation from '../../../pages/__tests__/helpers/recordNavigation'
import ar from '../../../../i18n/locales/ar/operations.json'
import en from '../../../../i18n/locales/en/operations.json'

const js = (code: string) => ts.transpileModule(code, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
const emptyQuery = () => ({ data: Vue.ref(undefined), isPending: Vue.ref(false), error: Vue.ref(null), refetch: async () => {} })
function load(file: string, extra: Record<string, unknown> = {}, props = { personal: false }) {
  const filename = resolve(import.meta.dirname, '../../../..', file)
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const code = compileScript(descriptor, { id: 'operations-record' }).content.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const bindings = {
    ...forms, ...navigation, OperationStepRow: {}, RequestList: {}, RequestForm: {},
    computed: Vue.computed, ref: Vue.ref, watch: Vue.watch, nextTick: Vue.nextTick, _defineComponent: Vue.defineComponent,
    useRoute: () => ({ params: { id: '7' }, query: {}, hash: '' }), useRouter: () => ({ resolve: () => ({ fullPath: '/operations' }) }),
    useAccess: () => ({ can: () => true }), useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref('') }),
    useMe: () => ({ me: Vue.ref(null) }),
    useI18n: () => ({ t: (key: string) => key }), useHydrated: () => Vue.ref(true),
    useOperationProcess: emptyQuery, useOperationRequest: emptyQuery,
    useOperationProcessMutation: () => ({ mutateAsync: async () => {} }), useOperationRequestMutation: () => ({ mutateAsync: async () => {} }),
    useOperationExecutionKinds: emptyQuery, operationsStateTone: () => 'neutral', statusTag: (value: unknown) => value,
    formatDateTime: () => '2026-12-26', ...extra,
  }
  const component = new Function(...Object.keys(bindings), js(code))(...Object.values(bindings))
  const scope = Vue.effectScope()
  const state = scope.run(() => component.setup(props, { expose: () => {}, emit: () => {} }))
  async function html() {
    const template = compileTemplate({ source: descriptor.template!.content, filename, id: 'operations-record', compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] } })
    const render = new Function('Vue', js(template.code))(Vue)
    const app = Vue.createSSRApp({ setup: () => ({ ...props, ...state }), render })
    const shell = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', [slots.default?.(), slots.aside?.(), slots.actions?.()]) })
    for (const name of ['SharedRecordPage', 'SharedRecordSection', 'SharedUnsavedChanges', 'SharedPropertiesPanel', 'SharedPropertyRow', 'SharedPersonAvatar', 'SharedListPage', 'SharedActionModal', 'RequestList', 'UAlert', 'UButton', 'UTextarea', 'UFormField', 'SharedInlineConfirm', 'OperationStepRow', 'SharedFileField', 'SharedForbiddenState']) app.component(name, shell)
    app.component('RequestForm', Vue.defineComponent({ props: ['selectionLocked'], setup: props => () => Vue.h('div', { 'data-selection-locked': String(Boolean(props.selectionLocked)) }) }))
    return renderToString(app)
  }
  return { state, html, stop: () => scope.stop() }
}

describe('operations record boundaries', () => {
  it('does not read or submit a file upload in a demo request record', async () => {
    const mutateAsync = vi.fn()
    const page = load('app/components/operations/RequestRecord.vue', {
      useMe: () => ({ me: Vue.ref({ platform: { is_demo: true } }) }),
      useOperationRequest: () => ({ ...emptyQuery(), data: Vue.ref({ allowed_actions: { edit: true } }) }),
      useOperationRequestMutation: () => ({ mutateAsync }),
    })
    await page.state.upload({ target: { files: [{ name: 'sample.txt', size: 1 }] } })
    expect(mutateAsync).not.toHaveBeenCalled()
    page.stop()
  })

  it.each([false, true])('requests manager-only kinds only when management capability is %s', (canManage) => {
    const requested: string[] = []
    const page = load('app/pages/settings/apps/operations/processes/[id]/index.vue', {
      useAccess: () => ({ can: () => canManage }),
      useOperationExecutionKinds: (enabled = true) => { if (Vue.toValue(enabled)) requested.push('execution-kinds'); return emptyQuery() },
    })
    expect(requested).toEqual(canManage ? ['execution-kinds'] : [])
    page.stop()
  })

  it.each([[ar, 'أُغلق الطلب بقرار خارجي'], [en, 'Request closed by an external decision']] as const)('labels external closures in the rendered history', async (messages, expected) => {
    const request = { id: 7, name: 'Leave request', state: 'withdrawn', purpose: 'employee', process: { id: 2, name: 'Approval' }, requester: { id: 3, user_id: 3, name: 'Requester' }, created_at: '2026-12-26', description: '', steps: [], target: null, attachments: [], allowed_actions: {}, events: [{ id: 9, kind: 'closed_externally', actor: { id: 4, name: 'Manager' }, created_at: '2026-12-26', comment: 'Native decision' }] }
    const page = load('app/components/operations/RequestRecord.vue', {
      useOperationRequest: () => ({ ...emptyQuery(), data: Vue.ref(request) }),
      useMe: () => ({ me: Vue.ref(null) }),
    useI18n: () => ({ t: (key: string) => key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown>)?.[part], messages) ?? key }),
    })
    expect(await page.html()).toContain(expected)
    page.stop()
  })

  it('keeps the created draft and locks its selectors after submit fails, then retries the same draft', async () => {
    let nextId = 8
    const records = new Map<number, Record<string, unknown>>()
    let failSubmit = true
    const page = load('app/components/operations/RequestCreate.vue', {
      useOperationProcesses: emptyQuery,
      useOperationRequestMutation: () => ({ mutateAsync: async (input: { action: string; id?: number; body: Record<string, unknown> }) => {
        if (input.action === 'create') {
          const record = { ...input.body, id: nextId++, revision: 0, allowed_actions: { submit: true } }
          records.set(record.id, record)
          return record
        }
        const record = records.get(input.id!)!
        if (input.action === 'submit') {
          if (failSubmit) throw new Error('Reviewer unavailable')
          return { ...record, state: 'pending' }
        }
        Object.assign(record, input.body, { revision: Number(record.revision) + 1 })
        return record
      } }),
    })
    await expect(page.state.save({ name: 'Request', description: '', process_id: 3, target_id: 9 }, { submitAfter: true })).rejects.toThrow('Reviewer unavailable')
    expect(await page.html()).toContain('data-selection-locked="true"')
    failSubmit = false
    const result = await page.state.save({ name: 'Updated request', description: 'Retry', process_id: 3, target_id: 9 }, { submitAfter: true })
    expect(records.size).toBe(1)
    expect(result).toMatchObject({ id: 8, name: 'Updated request', state: 'pending', process_id: 3, target_id: 9 })
    page.stop()
  })
})
