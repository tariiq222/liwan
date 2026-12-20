import { resolve } from 'node:path'
import * as Vue from 'vue'
import type { FinancePartnerCreditLimit, FinancePartnerCreditLimitPatch } from '@liwan/contracts'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer, type HostNode } from '@liwan/ui/test/helpers/hostRenderer'
import { ApiError } from '../../../composables/useApi'
import * as formatAmount from '../invoices/formatAmount'
import * as partnerCreditLimit from '../partnerCreditLimit'
import arFinance from '../../../../i18n/locales/ar/finance.json'
import arCommon from '../../../../i18n/locales/ar/common.json'
import arUi from '../../../../../../packages/ui/i18n/locales/ar/ui.json'

const arMessages: Record<string, string> = {
  'app.saveFailed': arUi.app.saveFailed,
  'app.cancel': arUi.app.cancel,
  'app.back': arUi.app.back,
  'errors.generic': arUi.errors.generic,
  'errors.saveUncertain': arCommon.errors.saveUncertain,
  'finance.partners.creditLimit.editorTitle': arFinance.finance.partners.creditLimit.editorTitle,
  'finance.partners.creditLimit.editorHint': arFinance.finance.partners.creditLimit.editorHint,
  'finance.partners.creditLimit.currencyNote': arFinance.finance.partners.creditLimit.currencyNote,
  'finance.partners.creditLimit.modeLabel': arFinance.finance.partners.creditLimit.modeLabel,
  'finance.partners.creditLimit.defaultOption': arFinance.finance.partners.creditLimit.defaultOption,
  'finance.partners.creditLimit.defaultOptionHint': arFinance.finance.partners.creditLimit.defaultOptionHint,
  'finance.partners.creditLimit.customOption': arFinance.finance.partners.creditLimit.customOption,
  'finance.partners.creditLimit.customOptionHint': arFinance.finance.partners.creditLimit.customOptionHint,
  'finance.partners.creditLimit.amountLabel': arFinance.finance.partners.creditLimit.amountLabel,
  'finance.partners.creditLimit.amountHint': arFinance.finance.partners.creditLimit.amountHint,
  'finance.partners.creditLimit.amountPlaceholder': arFinance.finance.partners.creditLimit.amountPlaceholder,
  'finance.partners.creditLimit.save': arFinance.finance.partners.creditLimit.save,
  'finance.partners.creditLimit.conflictTitle': arFinance.finance.partners.creditLimit.conflictTitle,
  'finance.partners.creditLimit.conflictBody': arFinance.finance.partners.creditLimit.conflictBody,
  'finance.partners.creditLimit.reload': arFinance.finance.partners.creditLimit.reload,
  'finance.partners.creditLimit.viewOnly': arFinance.finance.partners.creditLimit.viewOnly,
  'finance.partners.creditLimit.errors.required': arFinance.finance.partners.creditLimit.errors.required,
  'finance.partners.creditLimit.errors.invalid': arFinance.finance.partners.creditLimit.errors.invalid,
  'finance.partners.creditLimit.errors.tooLarge': arFinance.finance.partners.creditLimit.errors.tooLarge,
  'finance.partners.creditLimit.errors.sameAsDefault': arFinance.finance.partners.creditLimit.errors.sameAsDefault,
  'finance.partners.creditLimit.errors.amountInvalid': arFinance.finance.partners.creditLimit.errors.amountInvalid,
  'finance.partners.creditLimit.errors.conflict': arFinance.finance.partners.creditLimit.errors.conflict,
  'finance.partners.creditLimit.errors.forbidden': arFinance.finance.partners.creditLimit.errors.forbidden,
  'finance.partners.creditLimit.errors.notFound': arFinance.finance.partners.creditLimit.errors.notFound,
  'finance.partners.creditLimit.errors.reloadFailed': arFinance.finance.partners.creditLimit.errors.reloadFailed,
}

const makeRecord = (overrides: Partial<FinancePartnerCreditLimit> = {}): FinancePartnerCreditLimit => ({
  partner_id: 13,
  currency: 'SAR',
  credit_limit: 7500,
  use_partner_credit_limit: false,
  account_default_credit_limit: 7500,
  open_cheque_amount: 0,
  can_manage: true,
  ...overrides,
})

const passthrough = Vue.defineComponent({
  inheritAttrs: false,
  setup(_, { attrs, slots }) {
    return () => Vue.h('div', attrs, slots.default?.())
  },
})

const formStub = Vue.defineComponent({
  inheritAttrs: false,
  emits: ['submit'],
  setup(_, { attrs, emit, slots }) {
    return () => Vue.h('form', { ...attrs, onSubmit: () => emit('submit') }, slots.default?.())
  },
})

const optionCardsStub = Vue.defineComponent({
  inheritAttrs: false,
  props: ['modelValue', 'options', 'disabled'],
  emits: ['update:modelValue'],
  setup(props, { attrs, emit }) {
    return () => Vue.h('div', { ...attrs, 'data-selected': props.modelValue }, (props.options as Array<{ value: string; label: string }>).map(option =>
      Vue.h('button', {
        'data-mode': option.value,
        disabled: props.disabled,
        onClick: () => emit('update:modelValue', option.value),
      }, option.label),
    ))
  },
})

const moneyFieldStub = Vue.defineComponent({
  inheritAttrs: false,
  props: ['modelValue', 'error', 'disabled'],
  emits: ['update:modelValue'],
  setup(props, { attrs, emit }) {
    return () => Vue.h('div', { ...attrs, 'data-amount-value': props.modelValue, 'data-field-error': props.error ?? '' }, [
      Vue.h('input', {
        'data-amount-input': true,
        value: props.modelValue,
        disabled: props.disabled,
        onInput: (value: string) => emit('update:modelValue', value),
      }),
      props.error ? Vue.h('span', { 'data-testid': 'field-error-text' }, props.error) : null,
    ])
  },
})

const stubs = {
  ...DEFAULT_STUBS,
  SharedUnsavedChanges: passthrough,
  SharedFormSection: passthrough,
  SharedFormActions: passthrough,
  SharedOptionCards: optionCardsStub,
  SharedMoneyField: moneyFieldStub,
  UForm: formStub,
}

const textOf = (node: HostNode): string => (node.type === 'comment' ? '' : node.text ?? '') + node.children.map(textOf).join('')
const settle = async () => {
  await new Promise(resolveWait => setTimeout(resolveWait))
  await Vue.nextTick()
}

function mountForm(
  initial: FinancePartnerCreditLimit,
  mutateAsync: (input: { partnerId: number; patch: FinancePartnerCreditLimitPatch }) => Promise<FinancePartnerCreditLimit>,
) {
  vi.stubGlobal('document', { querySelector: () => null })
  const currentRecord = Vue.ref(initial)
  const component = loadShared(resolve(import.meta.dirname, '../PartnerCreditLimitForm.vue'), {
    messages: arMessages,
    modules: {
      '@/composables/finance/useFinancePartnerCreditLimit': {
        useSaveFinancePartnerCreditLimit: () => ({ mutateAsync, isPending: Vue.ref(false) }),
      },
      './invoices/formatAmount': formatAmount,
      './partnerCreditLimit': partnerCreditLimit,
    },
  })
  const app = hostRenderer.createApp({
    render: () => Vue.h(component, {
      record: currentRecord.value,
      backTo: `/finance/partners/${currentRecord.value.partner_id}`,
      reloadRecord: async () => currentRecord.value,
    }),
  })
  for (const [name, stub] of Object.entries(stubs)) app.component(name, stub)
  const root = createHostNode()
  app.mount(root)
  const chooseMode = async (mode: 'default' | 'custom') => {
    ;(findNode(root, node => node.props['data-mode'] === mode)!.props.onClick as () => void)()
    await settle()
  }
  const setAmount = async (amount: string) => {
    ;(findNode(root, node => node.props['data-amount-input'] === true)!.props.onInput as (v: string) => void)(amount)
    await settle()
  }
  const submit = async () => {
    ;(findNode(root, node => node.props['data-testid'] === 'finance-partner-credit-limit-form')!.props.onSubmit as () => void)()
    await settle()
  }
  return { app, root, currentRecord, chooseMode, setAmount, submit }
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('PartnerCreditLimitForm', () => {
  it('renders localized Arabic error messages for 403, 404, 409 and 422 without leaking raw server prose', async () => {
    const cases: Array<{
      name: string
      cause: ApiError
      expectedText: string
      rawProse: string
      targetTestId: string
      expectGeneralError: boolean
    }> = [
      {
        name: '403 forbidden',
        cause: new ApiError(403, 'forbidden', 'RAW_ENGLISH_FORBIDDEN_PROSE'),
        expectedText: arMessages['finance.partners.creditLimit.errors.forbidden']!,
        rawProse: 'RAW_ENGLISH_FORBIDDEN_PROSE',
        targetTestId: 'finance-partner-credit-limit-error',
        expectGeneralError: true,
      },
      {
        name: '404 not found',
        cause: new ApiError(404, 'not_found', 'RAW_ENGLISH_NOT_FOUND_PROSE'),
        expectedText: arMessages['finance.partners.creditLimit.errors.notFound']!,
        rawProse: 'RAW_ENGLISH_NOT_FOUND_PROSE',
        targetTestId: 'finance-partner-credit-limit-error',
        expectGeneralError: true,
      },
      {
        name: '409 non-conflict error',
        cause: new ApiError(409, 'locked_elsewhere', 'RAW_ENGLISH_409_OTHER_PROSE'),
        expectedText: arMessages['finance.partners.creditLimit.errors.conflict']!,
        rawProse: 'RAW_ENGLISH_409_OTHER_PROSE',
        targetTestId: 'finance-partner-credit-limit-error',
        expectGeneralError: true,
      },
      {
        name: '409 stale conflict',
        cause: new ApiError(409, 'conflict', 'RAW_ENGLISH_CONFLICT_PROSE'),
        expectedText: arMessages['finance.partners.creditLimit.conflictTitle']!,
        rawProse: 'RAW_ENGLISH_CONFLICT_PROSE',
        targetTestId: 'finance-partner-credit-limit-conflict',
        expectGeneralError: false,
      },
      {
        name: '422 credit_limit field error',
        cause: new ApiError(422, 'invalid', 'RAW_ENGLISH_422_FIELD_PROSE', 'credit_limit'),
        expectedText: arMessages['finance.partners.creditLimit.errors.amountInvalid']!,
        rawProse: 'RAW_ENGLISH_422_FIELD_PROSE',
        targetTestId: 'field-error-text',
        expectGeneralError: false,
      },
      {
        name: '422 non-field error',
        cause: new ApiError(422, 'invalid', 'RAW_ENGLISH_422_GENERAL_PROSE'),
        expectedText: arMessages['errors.generic']!,
        rawProse: 'RAW_ENGLISH_422_GENERAL_PROSE',
        targetTestId: 'finance-partner-credit-limit-error',
        expectGeneralError: true,
      },
    ]

    for (const scenario of cases) {
      const save = vi.fn(async () => {
        throw scenario.cause
      })
      const view = mountForm(makeRecord(), save)
      await view.chooseMode('custom')
      await view.setAmount('12000')
      await view.submit()

      const target = findNode(view.root, node => node.props['data-testid'] === scenario.targetTestId)
      expect(target, scenario.name).toBeTruthy()
      expect(textOf(target!), scenario.name).toContain(scenario.expectedText)
      expect(textOf(view.root), scenario.name).not.toContain(scenario.rawProse)
      const general = findNode(view.root, node => node.props['data-testid'] === 'finance-partner-credit-limit-error')
      expect(Boolean(general), scenario.name).toBe(scenario.expectGeneralError)
      view.app.unmount()
    }
  })

  it('resets record.partner_id and draft when switching partners even while dirty or in conflict', async () => {
    const partnerA = makeRecord({ partner_id: 13, use_partner_credit_limit: false, credit_limit: 7500, account_default_credit_limit: 7500 })
    const partnerB = makeRecord({ partner_id: 27, use_partner_credit_limit: true, credit_limit: 4000, account_default_credit_limit: 7500 })
    const partnerC = makeRecord({ partner_id: 42, use_partner_credit_limit: false, credit_limit: 5000, account_default_credit_limit: 5000 })

    let failNextConflict = false
    const save = vi.fn(async ({ partnerId, patch }: { partnerId: number; patch: FinancePartnerCreditLimitPatch }) => {
      if (failNextConflict) {
        failNextConflict = false
        throw new ApiError(409, 'conflict', 'stale')
      }
      return makeRecord({
        partner_id: partnerId,
        use_partner_credit_limit: patch.use_partner_credit_limit,
        credit_limit: patch.use_partner_credit_limit ? patch.credit_limit : patch.expected_default_credit_limit,
        account_default_credit_limit: patch.expected_default_credit_limit,
      })
    })

    const view = mountForm(partnerA, save)

    // Make partner A dirty, and verify a background refresh for partner A keeps the dirty draft.
    await view.chooseMode('custom')
    await view.setAmount('12000')
    view.currentRecord.value = { ...partnerA, credit_limit: 8000, account_default_credit_limit: 8000 }
    await settle()
    expect(findNode(view.root, node => node.props['data-amount-input'] === true)?.props.value).toBe('12000')

    // Switch to partner B while dirty: must reset record and draft to partner B.
    view.currentRecord.value = partnerB
    await settle()
    expect(findNode(view.root, node => node.props['data-testid'] === 'finance-partner-credit-limit-mode')?.props['data-selected']).toBe('custom')
    expect(findNode(view.root, node => node.props['data-amount-input'] === true)?.props.value).toBe('4000')

    // Submitting partner B sends partnerId 27 and partner B's expected values, never partner A's 13.
    await view.setAmount('9000')
    await view.submit()
    expect(save).toHaveBeenLastCalledWith({
      partnerId: 27,
      patch: {
        expected_credit_limit: 4000,
        expected_default_credit_limit: 7500,
        use_partner_credit_limit: true,
        credit_limit: 9000,
      },
    })

    // Trigger a 409 conflict on partner B, then switch to partner C while conflict is true.
    failNextConflict = true
    await view.setAmount('11000')
    await view.submit()
    expect(findNode(view.root, node => node.props['data-testid'] === 'finance-partner-credit-limit-conflict')).toBeTruthy()

    view.currentRecord.value = partnerC
    await settle()
    expect(findNode(view.root, node => node.props['data-testid'] === 'finance-partner-credit-limit-conflict')).toBeUndefined()
    expect(findNode(view.root, node => node.props['data-testid'] === 'finance-partner-credit-limit-mode')?.props['data-selected']).toBe('default')

    // Submitting partner C sends partnerId 42 and partner C's expected values.
    await view.chooseMode('custom')
    await view.setAmount('15000')
    await view.submit()
    expect(save).toHaveBeenLastCalledWith({
      partnerId: 42,
      patch: {
        expected_credit_limit: 5000,
        expected_default_credit_limit: 5000,
        use_partner_credit_limit: true,
        credit_limit: 15000,
      },
    })

    view.app.unmount()
  })
})
