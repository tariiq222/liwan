import { readFileSync } from 'node:fs'
import { compileScript, parse } from '@vue/compiler-sfc'
import * as contracts from '@liwan/contracts'
import type { AiCompanyNote, AiSettings, AiTenantConfig } from '@liwan/contracts'
import ts from 'typescript'
import * as Vue from 'vue'
import { renderToString } from 'vue/server-renderer'
import { describe, expect, it } from 'vitest'

/*
 * What the cards of the AI settings that carry a decision of the customer offer: the real <script setup> and template of
 * each, with the shared pieces as stand-ins, for the customer's manager and for the vendor support account.
 */
const t = (key: string) => key
const labelled = (name: string) => Vue.defineComponent({
  inheritAttrs: false,
  setup: (_props, { attrs, slots }) => () => Vue.h('div', { 'data-tag': name, 'data-edit': attrs['can-edit'] ?? attrs.canEdit, 'data-disabled': attrs.disabled }, [String(attrs.label ?? attrs['aria-label'] ?? ''), slots.actions?.(), slots.default?.()]),
})
const TAGS = ['SharedRecordSection', 'SharedSubCard', 'SharedFormActions', 'SharedInlineConfirm', 'SharedPageState', 'UAlert', 'UBadge', 'UButton', 'UCheckbox',
  'SharedSettingsCard', 'UFormField', 'UInput', 'USelect', 'UInputNumber', 'USelectMenu', 'USwitch', 'SharedSettingRow']

function load(file: string, mayDecide: boolean, notes: AiCompanyNote[], writable = true): Vue.Component {
  const filename = new URL(`../${file}`, import.meta.url).pathname
  const code = ts.transpileModule(compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: file, inlineTemplate: true }).content, {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, esModuleInterop: true },
  }).outputText
  const mutation = () => ({ mutateAsync: async () => undefined, isPending: Vue.ref(false) })
  const modules: Record<string, unknown> = {
    vue: Vue,
    '@liwan/contracts': contracts,
    '@liwan/ui/app/utils/formatDate': { formatDate: (value: string) => value },
    '@/composables/useAdminRoles': { useAdminRoleDetails: () => ({ data: Vue.ref(undefined) }) },
    '@/composables/useApi': { ApiError: class extends Error {} },
    '@/utils/formFeedback': { saveErrorMessage: () => '' },
    '@/composables/settings/useApprovalSettingsLock': { useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(undefined) }) },
    '@/composables/settings/useSettingsForm': {
      useSettingsForm: ({ source, read }: { source: () => unknown; read: (value: unknown) => object }) => ({
        draft: Vue.ref(read(source())), state: Vue.ref({ saving: false, reloading: false }), save: () => undefined, revert: () => undefined, reload: () => undefined,
      }),
    },
    '@/composables/ai/useAiSettings': {
      useSaveAiSettings: mutation, useSaveAiKey: mutation, useRemoveAiKey: mutation, useSaveAiAgent: mutation, useRebuildAiKnowledge: mutation, useSaveAiRetention: mutation, useSaveAiLeaverRetention: mutation,
      useSignAiConsent: mutation, useRevokeAiConsent: mutation, useDecideAiCompanyNote: mutation,
      useAiCompanyMemory: () => ({ data: Vue.ref({ items: notes, total: notes.length }), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: () => undefined }),
    },
  }
  const globals = {
    ref: Vue.ref, computed: Vue.computed, useI18n: () => ({ t, te: () => true, locale: Vue.ref('en') }), useHydrated: () => Vue.ref(true),
    useToast: () => ({ add: () => undefined }), useAccess: () => ({ mayDecide: Vue.ref(mayDecide), can: () => writable }),
    useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(undefined) }),
  }
  const exports: { default?: Vue.Component } = {}
  new Function('require', 'exports', ...Object.keys(globals), code)((name: string) => {
    if (name in modules) return modules[name]
    throw new Error(`${file} imports ${name}; declare it in modules`)
  }, exports, ...Object.values(globals))
  return exports.default!
}

async function render(file: string, mayDecide: boolean, props: Record<string, unknown> = {}, notes: AiCompanyNote[] = [], writable = true) {
  const app = Vue.createSSRApp({ render: () => Vue.h(load(file, mayDecide, notes, writable), { reloadSettings: async () => undefined, reloadConfig: async () => undefined, reloadAgents: async () => undefined, ...props }) })
  for (const tag of TAGS) app.component(tag, labelled(tag))
  return renderToString(app)
}

const settings = (signed: boolean) => ({
  consent: {
    signed: signed ? { user: { id: 7, name: 'Huda' }, signed_at: '2026-12-01T09:00:00Z', text_version: '1' } : null,
    required_version: '1', text_hash: 'hash', text_ar: 'نص الإقرار', text_en: 'The acknowledgement',
  },
}) as unknown as AiSettings

describe('the AI acknowledgement', () => {
  it.each([[false, 'ai.settings.consent.sign'], [true, 'ai.settings.consent.revoke']])('signed: %s offers the customer %s and vendor support nothing', async (signed, action) => {
    expect(await render('AiConsentCard.vue', true, { settings: settings(signed) })).toContain(`>${action}<`)
    const support = await render('AiConsentCard.vue', false, { settings: settings(signed) })
    expect(support).toContain('The acknowledgement')
    expect(support).not.toContain('data-tag="UButton"')
    expect(support).not.toContain('data-tag="UCheckbox"')
  })
})

describe('the company notes', () => {
  const notes = [
    { id: 1, content: 'We answer within a day', status: 'proposed' },
    { id: 2, content: 'We write formally', status: 'approved' },
  ] as unknown as AiCompanyNote[]

  it('are decided by the customer and only read by vendor support', async () => {
    const manager = await render('AiCompanyMemoryCard.vue', true, {}, notes)
    for (const action of ['approve', 'reject', 'remove']) expect(manager).toContain(`>ai.settings.companyMemory.${action}<`)
    const support = await render('AiCompanyMemoryCard.vue', false, {}, notes)
    for (const note of notes) expect(support).toContain(note.content)
    expect(support).not.toContain('data-tag="UButton"')
  })
})

describe('the provider and its key', () => {
  const config = {
    key: { configured: true, provider: 'anthropic', model: 'claude-test', last4: 'abcd', updated_at: null, base_url: null },
    providers: [{ name: 'anthropic', needs_api_key: true, needs_base_url: false }],
  } as unknown as AiTenantConfig

  it('are chosen by the customer and seen read-only by vendor support', async () => {
    const props = { settings: { provider_mode: 'platform' }, reloadSettings: async () => undefined }
    const manager = await render('AiProviderCard.vue', true, props)
    expect(manager).toContain('data-edit="true"')
    expect(manager).not.toContain('data-disabled="true"')
    const support = await render('AiProviderCard.vue', false, props)
    expect(support).toContain('data-edit="false"')
    expect(support).toContain('data-disabled="true"')
  })

  it('offers the key form to the customer alone', async () => {
    const manager = await render('AiKeyCard.vue', true, { config })
    for (const action of ['save', 'remove']) expect(manager).toContain(`>ai.settings.key.${action}<`)
    const support = await render('AiKeyCard.vue', false, { config })
    expect(support).toContain('ai.settings.key.configured')
    expect(support).toContain('ai.settings.key.customerOnly')
    for (const tag of ['UButton', 'UInput', 'USelect']) expect(support).not.toContain(`data-tag="${tag}"`)
  })
})


describe('read-only AI settings', () => {
  it.each([
    ['AiProviderCard.vue', { settings: { provider_mode: 'platform' } }],
    ['AiPolicyCard.vue', { settings: { messages_per_user_monthly: 0, input_tokens_per_run: 0, external_send: 'draft_only' } }],
    ['AiRetentionCard.vue', { config: { retention_days: 30, leaver_retention_days: 0 } }],
    ['AiKnowledgeCard.vue', { settings: { knowledge_enabled: true } }],
    ['AiAgentCard.vue', { agent: { key: 'pmo', name: { ar: 'a', en: 'a' }, description: { ar: 'd', en: 'd' }, enabled: true, read_only: false, memory: true, role_ids: [], tools: [] }, roles: [] }],
  ])('%s disables its edit surface', async (file, props) => {
    const html = await render(file as string, true, props as Record<string, unknown>, [], false)
    expect(html).toContain('data-edit="false"')
    expect(html).not.toContain('data-disabled="false"')
  })

  it('keeps company notes readable and removes decision actions', async () => {
    const html = await render('AiCompanyMemoryCard.vue', true, {}, [{ id: 1, status: 'proposed', content: 'Company note' }] as AiCompanyNote[], false)
    expect(html).toContain('Company note')
    expect(html).not.toContain('data-tag="UButton"')
  })

  it('keeps the key metadata readable without an editable key form', async () => {
    const html = await render('AiKeyCard.vue', true, { config: { key: { configured: true, provider: 'test', model: 'test', last4: 'abcd' }, providers: [] } }, [], false)
    expect(html).toContain('ai.settings.key.configured')
    expect(html).not.toContain('data-tag="UInput"')
  })

  it('disables signing while still offering withdrawal of existing consent', async () => {
    const unsigned = await render('AiConsentCard.vue', true, { settings: settings(false) }, [], false)
    expect(unsigned).not.toContain('data-disabled="false"')
    const signed = await render('AiConsentCard.vue', true, { settings: settings(true) }, [], false)
    expect(signed).toContain('>ai.settings.consent.revoke<')
    expect(signed).toContain('data-disabled="false"')
  })
})
