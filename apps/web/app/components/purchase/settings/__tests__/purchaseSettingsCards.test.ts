import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import * as Vue from 'vue'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import { PurchaseOrderApprovalModeSchema, PurchaseProcessMissingDetailsSchema, PurchaseReceiptModeSchema, type PurchaseSettings } from '@liwan/contracts'
import type { PurchaseRefusal } from '../../../../composables/purchase/usePurchaseSettingsCard'
import { formatThresholdInput, parseThresholdInput } from '../../../../composables/purchase/purchaseSettingsInput'
import arSettings from '../../../../../i18n/locales/ar/purchase-settings.json'
import enSettings from '../../../../../i18n/locales/en/purchase-settings.json'

const settings: PurchaseSettings = {
  order_approval: 'off', order_threshold: 0, currency: { id: 2, name: 'SAR', symbol: 'ر.س' }, receipt_mode: 'manual', receipt_mode_effective: 'manual',
  approval: { process: null, ready: false, blocked_companies: [{ id: 1, name: 'الشركة', reason: 'no_process' }] }, revision: 3, can_manage: true,
}
const reloadSettings = async () => settings

// The stand-ins print what each card hands its shared parts, so the assertions read the card's decisions and not the markup.
const card = Vue.defineComponent({ inheritAttrs: false, props: ['title', 'canEdit'], setup: (props, { slots }) => () => Vue.h('section', { 'data-can-edit': String(props.canEdit) }, [props.title, slots.default?.()]) })
const field = Vue.defineComponent({ props: ['label', 'error'], setup: (props, { slots }) => () => Vue.h('div', { 'data-error': props.error ?? '' }, [props.label, slots.default?.()]) })
const options = Vue.defineComponent({ props: ['options', 'disabled'], setup: (props, { attrs }) => () => Vue.h('div', { 'data-testid': attrs['data-testid'], 'data-disabled': String(props.disabled) }, (props.options as { value: string; disabled?: boolean; disabledReason?: string }[]).map(item => Vue.h('i', { 'data-option': item.value, 'data-option-disabled': String(item.disabled ?? false) }, item.disabledReason))) })
const money = Vue.defineComponent({ inheritAttrs: false, props: ['modelValue', 'unit', 'unitLabel', 'disabled', 'error'], setup: (props, { attrs }) => () => Vue.h('div', { 'data-testid': attrs['data-testid'], 'data-disabled': String(props.disabled), 'data-unit': props.unit, 'data-unit-label': props.unitLabel, 'data-value': props.modelValue, 'data-error': props.error ?? '' }) })
const row = Vue.defineComponent({ props: ['label', 'description'], setup: (props, { slots }) => () => Vue.h('div', [props.label, ' | ', props.description, slots.default?.()]) })
const badge = Vue.defineComponent({ inheritAttrs: false, props: ['label', 'tone'], setup: (props, { attrs }) => () => Vue.h('span', { 'data-testid': attrs['data-testid'], 'data-tone': props.tone }, props.label) })
const button = Vue.defineComponent({ inheritAttrs: false, props: ['label', 'disabled'], setup: (props, { attrs }) => () => Vue.h('button', { 'data-testid': attrs['data-testid'], disabled: props.disabled }, props.label) })
const confirm = Vue.defineComponent({ props: ['title', 'confirmLabel'], setup: (props) => () => Vue.h('div', { 'data-testid': 'confirm' }, [props.title, props.confirmLabel]) })
const stubs = { SharedSettingsCard: card, UFormField: field, SharedOptionCards: options, SharedMoneyField: money, SharedSettingRow: row, SharedStatusBadge: badge, UButton: button, SharedInlineConfirm: confirm }

class ApiError extends Error {}
const cardState = (draft: Record<string, unknown>, refusal: PurchaseRefusal | null = null) => ({ draft: Vue.ref(draft), state: Vue.ref({ saving: false, reloading: false, message: refusal ? 'REFUSED' : '' }), save: () => {}, revert: () => {}, reload: () => {}, refusal: Vue.ref(refusal) })
const messages = { 'purchaseSettings.approval.process.none': 'NONE', 'purchaseSettings.approval.process.ready': 'READY {name}', 'purchaseSettings.approval.process.notReady': 'NOT-READY {name}', 'purchaseSettings.approval.process.create': 'CREATE', 'purchaseSettings.approval.process.confirmTitle': 'CONFIRM-TITLE', 'purchaseSettings.approval.process.confirmAction': 'DO-IT', 'purchaseSettings.approval.thresholdInvalid': 'BAD-AMOUNT', 'purchaseSettings.approval.everyCompanyManager': 'EVERY-COMPANY', 'purchaseSettings.approval.processMissingIn': 'MISSING-IN {companies}', 'app.listSeparator': ', ', 'purchaseSettings.receipt.options.manual': 'MANUAL' }

function renderApproval(props: Partial<{ settings: PurchaseSettings; canEdit: boolean }>, draft: Record<string, unknown> = { order_approval: 'off', order_threshold: 0 }, locked = false, refusal: PurchaseRefusal | null = null) {
  return renderShared(resolve(import.meta.dirname, '../PurchaseApprovalCard.vue'), { settings, canEdit: true, reloadSettings, ...props }, {}, {
    hydrated: true,
    messages,
    stubs,
    modules: {
      '@/composables/settings/useApprovalSettingsLock': { useApprovalSettingsLock: () => ({ locked: Vue.ref(locked), reason: Vue.ref(undefined) }) },
      '@/composables/useMe': { useMe: () => ({ me: Vue.ref({ company: { id: 1 } }) }) },
      '@liwan/contracts': { PurchaseOrderApprovalModeSchema, PurchaseProcessMissingDetailsSchema },
      '@/utils/formFeedback': { saveErrorMessage: () => 'FAILED' },
      '@/composables/purchase/purchaseSettingsInput': { formatThresholdInput, parseThresholdInput },
      '@/composables/purchase/usePurchaseSettings': { useCreateDefaultPurchaseProcess: () => ({ mutateAsync: async () => {}, isPending: Vue.ref(false) }) },
      '@/composables/purchase/usePurchaseSettingsCard': { usePurchaseSettingsCard: () => cardState(draft, refusal) },
    },
  })
}

describe('PurchaseApprovalCard', () => {
  it('offers the three approval modes and keeps the limit off until the mode that uses it', async () => {
    const html = await renderApproval({})
    for (const mode of ['off', 'always', 'above_threshold']) expect(html).toContain(`data-option="${mode}"`)
    expect(html).toContain('data-testid="purchase-order-threshold" data-disabled="true"')
    const above = await renderApproval({}, { order_approval: 'above_threshold', order_threshold: 25000 })
    expect(above).toContain('data-testid="purchase-order-threshold" data-disabled="false"')
    expect(above).toContain('data-value="25000"')
  })

  it('shows the limit in the root company currency', async () => {
    const html = await renderApproval({})
    expect(html).toContain('data-unit="ر.س"')
    expect(html).toContain('data-unit-label="SAR"')
  })

  it('says there is no process and offers to create the default one while the gate cannot decide', async () => {
    const html = await renderApproval({})
    expect(html).toContain('NONE')
    expect(html).toContain('data-testid="purchase-create-default-process"')
    expect(html).toContain('data-tone="warning"')
  })

  it('names a process that is not ready and still offers the default one', async () => {
    const html = await renderApproval({ settings: { ...settings, approval: { process: { id: 7, name: 'مشتريات' }, ready: false, blocked_companies: [{ id: 1, name: 'الشركة', reason: 'no_approver' }] } } })
    expect(html).toContain('NOT-READY مشتريات')
    expect(html).toContain('data-testid="purchase-create-default-process"')
  })

  it('names a ready process and offers no creation', async () => {
    const html = await renderApproval({ settings: { ...settings, approval: { process: { id: 7, name: 'مشتريات' }, ready: true, blocked_companies: [] } } })
    expect(html).toContain('READY مشتريات')
    expect(html).toContain('data-tone="success"')
    expect(html).not.toContain('purchase-create-default-process')
  })

  const approval = (blocked_companies: PurchaseSettings['approval']['blocked_companies']) => ({ settings: { ...settings, approval: { process: { id: 7, name: 'مشتريات' }, ready: true, blocked_companies } } })

  it('names the other companies that block approval and why, and leaves the working company to its own row', async () => {
    const html = await renderApproval(approval([{ id: 1, name: 'الشركة', reason: 'no_process' }, { id: 4, name: 'فرع جدة', reason: 'no_process' }, { id: 5, name: 'فرع الدمام', reason: 'no_approver' }]))
    expect(html).toContain('فرع جدة | purchaseSettings.approval.blocked.no_processHint')
    expect(html).toContain('فرع الدمام | purchaseSettings.approval.blocked.no_approverHint')
    expect(html).not.toContain('الشركة | ')
    expect(html).not.toContain('data-option-disabled="true"')
  })

  it('keeps every mode visible but offers only «off» to a manager of some companies, and says who can switch approval on', async () => {
    const html = await renderApproval(approval(null), { order_approval: 'above_threshold', order_threshold: 25000 })
    expect(html).toContain('data-option="off" data-option-disabled="false"')
    for (const mode of ['always', 'above_threshold']) expect(html).toContain(`data-option="${mode}" data-option-disabled="true">EVERY-COMPANY`)
    expect(html).toContain('data-testid="purchase-order-approval" data-disabled="false"')
    expect(html).toContain('data-testid="purchase-order-threshold" data-disabled="false"')
    expect(await renderApproval({ ...approval(null), canEdit: false })).not.toContain('EVERY-COMPANY')
  })

  it('explains a refusal at the mode, with the companies it names', async () => {
    const draft = { order_approval: 'always', order_threshold: 0 }
    const details = { companies: [{ id: 4, name: 'فرع جدة' }, { id: 5, name: 'فرع الدمام' }] }
    expect(await renderApproval({}, draft, false, { field: 'order_approval', code: 'approval_process_missing', details })).toContain('data-error="MISSING-IN فرع جدة, فرع الدمام"')
    expect(await renderApproval({}, draft, false, { field: 'order_approval', code: 'approval_branches_unverified' })).toContain('data-error="REFUSED"')
  })

  it('is read only for a caller who cannot manage: disabled fields and no process button', async () => {
    const html = await renderApproval({ canEdit: false })
    expect(html).toContain('data-testid="purchase-order-approval" data-disabled="true"')
    expect(html).toContain('data-testid="purchase-order-threshold" data-disabled="true"')
    expect(html).not.toContain('purchase-create-default-process')
  })

  it('is read only for a locked support account, including the default process', async () => {
    const html = await renderApproval({}, { order_approval: 'above_threshold', order_threshold: 25000 }, true)
    expect(html).toContain('data-can-edit="false"')
    expect(html).toContain('data-testid="purchase-order-approval" data-disabled="true"')
    expect(html).toContain('data-testid="purchase-order-threshold" data-disabled="true"')
    expect(html).not.toContain('purchase-create-default-process')
  })
})

describe('PurchaseReceiptCard', () => {
  const render = (props: Partial<{ settings: PurchaseSettings; canEdit: boolean }>) => renderShared(resolve(import.meta.dirname, '../PurchaseReceiptCard.vue'), { settings, canEdit: true, reloadSettings, ...props }, {}, {
    hydrated: true,
    messages,
    stubs,
    modules: {
      '@liwan/contracts': { PurchaseReceiptModeSchema },
      '@/composables/purchase/usePurchaseSettingsCard': { usePurchaseSettingsCard: () => cardState({ receipt_mode: 'manual' }) },
    },
  })

  it('offers the manual mode and shows the mode in force, read only', async () => {
    const html = await render({})
    expect(html).toContain('data-option="manual"')
    expect(html).toContain('data-testid="purchase-receipt-effective"')
    expect(html).toContain('>MANUAL<')
    expect(html).toContain('data-testid="purchase-receipt-mode" data-disabled="false"')
  })

  it('disables the choice for a caller who cannot manage', async () => {
    expect(await render({ canEdit: false })).toContain('data-testid="purchase-receipt-mode" data-disabled="true"')
  })
})

describe('PurchasePresetsCard', () => {
  const presets = [{ key: 'services', values: { receipt_mode: 'manual' }, matches: true }, { key: 'trading', values: { receipt_mode: 'manual' }, matches: false }]
  const render = (props: Record<string, unknown>) => renderShared(resolve(import.meta.dirname, '../PurchasePresetsCard.vue'), { settings, presets, canEdit: true, reloadSettings, reloadPresets: async () => undefined, ...props }, {}, {
    hydrated: true,
    messages,
    stubs,
    modules: {
      '@/utils/formFeedback': { saveErrorMessage: () => 'FAILED' },
      '@/composables/useApi': { ApiError },
      '@/composables/purchase/purchasePresetPreview': { PURCHASE_PRESET_LABEL_KEYS: { receipt_mode: 'x' }, PURCHASE_PRESET_OPTION_NAMESPACES: { receipt_mode: 'y' }, purchasePresetChanges: () => [] },
      '@/composables/purchase/usePurchaseApplyPreset': { useApplyPurchasePreset: () => ({ mutateAsync: async () => {}, isPending: Vue.ref(false) }) },
    },
  })

  it('lists every preset the server offers', async () => {
    const html = await render({})
    expect(html).toContain('data-testid="purchase-presets"')
    expect(html).toContain('data-option="services"')
    expect(html).toContain('data-option="trading"')
  })

  it('locks the choice for a caller who cannot manage', async () => {
    expect(await render({ canEdit: false })).toContain('data-testid="purchase-presets" data-disabled="true"')
  })
})

describe('the purchase settings strings', () => {
  const at = (tree: unknown, path: string) => path.split('.').reduce<unknown>((node, key) => (node as Record<string, unknown> | undefined)?.[key], tree)
  const missing = (tree: unknown, locale: string, paths: string[]) => paths.filter(path => typeof at(tree, path) !== 'string' || at(tree, path) === '').map(path => `${locale}: ${path}`)

  it('has a label and a hint for every choice the contract allows, in both languages', () => {
    const paths = [
      ...PurchaseOrderApprovalModeSchema.options.flatMap(value => [`approval.options.${value}`, `approval.options.${value}Hint`]),
      ...PurchaseReceiptModeSchema.options.flatMap(value => [`receipt.options.${value}`, `receipt.options.${value}Hint`]),
    ]
    expect([...missing(arSettings.purchaseSettings, 'ar', paths), ...missing(enSettings.purchaseSettings, 'en', paths)]).toEqual([])
  })

  it('names every preset in both languages and uses no em dash', () => {
    const paths = ['services', 'trading', 'contracting', 'import_distribution'].flatMap(value => [`presets.${value}`, `presets.${value}Hint`])
    expect([...missing(arSettings.purchaseSettings, 'ar', paths), ...missing(enSettings.purchaseSettings, 'en', paths)]).toEqual([])
    expect(JSON.stringify([arSettings, enSettings])).not.toContain('—')
  })

  it('explains in both languages why a company blocks approval and who switches it on', () => {
    const paths = ['blocked.no_process', 'blocked.no_processHint', 'blocked.no_approver', 'blocked.no_approverHint', 'everyCompanyManager', 'processMissingIn'].map(path => `approval.${path}`)
    expect([...missing(arSettings.purchaseSettings, 'ar', paths), ...missing(enSettings.purchaseSettings, 'en', paths)]).toEqual([])
  })

  it('translates the refusals of the approval settings', () => {
    for (const tree of [arSettings.errors.codes, enSettings.errors.codes]) {
      expect(Object.keys(tree).sort()).toEqual(['approval_branches_unverified', 'approval_process_missing', 'process_in_use'])
    }
  })
})
