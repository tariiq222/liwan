import type { FinanceJournal } from '@liwan/contracts'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, nextTick, reactive, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import JournalEditor from '../JournalEditor.vue'

const sections = vi.hoisted(() => ({ value: { 'finance.cheques': true } as Record<string, boolean> }))
vi.mock('@/utils/formFeedback', () => import('../../../../utils/formFeedback'))
vi.mock('../../AccountPicker.vue', () => ({
  default: defineComponent({
    name: 'AccountPicker',
    props: ['modelValue', 'id', 'ariaLabel', 'selectedLabel', 'allow'],
    setup: props => () => h('div', {
      id: props.id,
      'data-account-picker': String(props.modelValue ?? ''),
      'data-allows': props.allow ? [
        { id: 1, account_type: 'asset_current', reconcile: true }, { id: 2, account_type: 'asset_current', reconcile: false },
        { id: 3, account_type: 'asset_receivable', reconcile: true }, { id: 9, account_type: 'asset_cash', reconcile: false },
      ].map(account => props.allow(account)).join() : 'any',
    }),
  }),
}))
vi.mock('@/composables/useTenantSections', () => ({ useTenantSections: () => computed(() => sections.value) }))
vi.mock('@/composables/finance/useFinanceRecords', () => ({
  useCreateSetupJournal: () => ({ mutateAsync: async () => ({}), isPending: { value: false } }),
  usePatchSetupJournal: () => ({ mutateAsync: async () => ({}), isPending: { value: false } }),
}))

const BANK: FinanceJournal = {
  id: 6, name: 'Cheques', code: 'CHK', type: 'bank', currency: 'SAR', default_account: { id: 9, name: 'Bank' }, active: true,
  bank_acc_number: 'SA0380000000608010167519', bank_name: 'Al Rajhi', check_manual_sequencing: true, check_next_number: '1001',
  inbound_payment_methods: [{ id: 10, code: 'manual', name: 'Manual', payment_account: { id: 21, name: 'Checks in hand' } }],
  outbound_payment_methods: [{ id: 11, code: 'check_printing', name: 'Check', payment_account: { id: 22, name: 'Cheques issued' } }],
}
const SALE: FinanceJournal = {
  id: 1, name: 'Sales', code: 'INV', type: 'sale', currency: 'SAR', default_account: null, active: true,
  bank_acc_number: null, bank_name: null, check_manual_sequencing: null, check_next_number: null,
  inbound_payment_methods: [], outbound_payment_methods: [],
}

afterEach(() => { sections.value = { 'finance.cheques': true }; vi.unstubAllGlobals() })

async function render(journal?: FinanceJournal) {
  vi.stubGlobal('ref', ref)
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('reactive', reactive)
  vi.stubGlobal('nextTick', nextTick)
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  const app = createSSRApp(JournalEditor, { journal })
  const pass = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
  app.component('SharedUnsavedChanges', pass)
    .component('SharedFormActions', pass)
    .component('UForm', defineComponent({ setup: (_, { slots }) => () => h('form', slots.default?.()) }))
    .component('UAlert', defineComponent({ props: ['title', 'description'], setup: (props, { slots }) => () => h('div', { 'data-alert': props.title }, [props.title, props.description, slots.default?.()]) }))
    .component('UButton', defineComponent({ props: ['label', 'disabled'], setup: (props) => () => h('button', { disabled: !!props.disabled }, props.label) }))
    .component('UFormField', defineComponent({ props: ['label', 'help', 'error'], setup: (props, { slots }) => () => h('div', { 'data-field': props.label ?? '', 'data-help': props.help ?? '', 'data-error': props.error ?? '' }, slots.default?.()) }))
    .component('UInput', defineComponent({ props: ['modelValue', 'disabled'], setup: (props, { attrs }) => () => h('input', { ...attrs, value: props.modelValue ?? '', disabled: !!props.disabled }) }))
    .component('USelect', defineComponent({ props: ['modelValue', 'items'], setup: (props, { attrs }) => () => h('select', { ...attrs, 'data-items': (props.items ?? []).length }, (props.items ?? []).map((item: { label: string }) => h('option', item.label))) }))
    .component('USwitch', defineComponent({ props: ['modelValue', 'disabled'], setup: (props, { attrs }) => () => h('button', { ...attrs, type: 'button', disabled: !!props.disabled, 'data-on': String(!!props.modelValue) }, String(!!props.modelValue)) }))
  return await renderToString(app)
}

describe('JournalEditor bank and cheque settings', () => {
  it('shows the bank fields, payment method accounts and check sequencing for a bank journal while the cheques section is open', async () => {
    const html = await render(BANK)
    expect(html).toContain('financeRecords.journals.form.bankSection')
    expect(html).toContain('data-testid="finance-record-journal-bank-acc"')
    expect(html).toContain('data-testid="finance-record-journal-bank-name"')
    expect(html).toContain('id="finance-record-journal-account"')
    expect(html).toContain('id="finance-record-journal-in-manual"')
    expect(html).toContain('id="finance-record-journal-out-check_printing"')
    expect(html).toContain('data-testid="finance-record-journal-check-manual"')
    expect(html).toContain('data-testid="finance-record-journal-check-next"')
    expect(html).toContain('data-on="true"')
  })

  it('hides the check sequencing while the cheques section is switched off, keeping the bank fields', async () => {
    sections.value = { 'finance.cheques': false }
    const html = await render(BANK)
    expect(html).toContain('data-testid="finance-record-journal-bank-acc"')
    expect(html).toContain('id="finance-record-journal-in-manual"')
    expect(html).not.toContain('finance-record-journal-check-manual')
    expect(html).not.toContain('finance-record-journal-check-next')
  })

  it('shows no bank fields on a new journal before its type is bank, nor on a sale journal', async () => {
    const fresh = await render()
    expect(fresh).toContain('finance-record-journal-type')
    expect(fresh).not.toContain('finance-record-journal-bank-acc')
    expect(fresh).not.toContain('finance-record-journal-check-manual')
    const sale = await render(SALE)
    expect(sale).not.toContain('finance-record-journal-bank-acc')
    expect(sale).not.toContain('finance-record-journal-check-manual')
  })

  it('limits the payment method pickers to what the server accepts, and leaves the default account picker open', async () => {
    const html = await render(BANK)
    const picker = (id: string) => html.match(new RegExp(`<div id="${id}"[^>]*data-allows="([^"]*)"`))?.[1]
    expect(picker('finance-record-journal-in-manual')).toBe('true,false,false,true')
    expect(picker('finance-record-journal-out-check_printing')).toBe('true,false,false,true')
  })
})
