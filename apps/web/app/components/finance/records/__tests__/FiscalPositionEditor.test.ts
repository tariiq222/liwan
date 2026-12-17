import type { FinanceFiscalPositionDetail, FinanceTax } from '@liwan/contracts'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, reactive, ref, toValue, type MaybeRefOrGetter } from 'vue'
import { renderToString } from 'vue/server-renderer'
import type { RecordParams } from '../recordParams'
import FiscalPositionEditor from '../FiscalPositionEditor.vue'

const ROOT_SALE_TAX: FinanceTax = {
  id: 101,
  name: 'ضريبة مبيعات 15% (الأم)',
  type_tax_use: 'sale',
  amount_type: 'percent',
  amount: 15,
  price_include: false,
  price_include_editable: false,
  tax_account: null,
  active: true,
  used: true,
}

const BRANCH_DEST_TAX: FinanceTax = {
  id: 202,
  name: 'ضريبة مبيعات 0% (الفرع)',
  type_tax_use: 'sale',
  amount_type: 'percent',
  amount: 0,
  price_include: false,
  price_include_editable: false,
  tax_account: null,
  active: true,
  used: false,
}

const taxQueryCalls = vi.hoisted(() => [] as RecordParams[])

vi.mock('@/utils/formFeedback', () => ({
  saveErrorMessage: () => 'error',
}))
vi.mock('@/composables/finance/useFiscalPositions', () => ({
  useCreateFiscalPosition: () => ({ mutateAsync: vi.fn(), isPending: ref(false) }),
  usePatchFiscalPosition: () => ({ mutateAsync: vi.fn(), isPending: ref(false) }),
}))
vi.mock('@/composables/finance/useFinanceRecords', () => ({
  useSetupTaxes: (params: MaybeRefOrGetter<RecordParams>) => {
    const resolved = toValue(params)
    taxQueryCalls.push(resolved)
    const items = resolved.include_ancestors === 'true'
      ? [ROOT_SALE_TAX, BRANCH_DEST_TAX]
      : [BRANCH_DEST_TAX]
    return { data: ref({ items, total: items.length }), isLoading: ref(false) }
  },
}))

afterEach(() => {
  taxQueryCalls.length = 0
  vi.unstubAllGlobals()
})

async function renderEditor(options: {
  me: { company: { id: number; name: string }; companies: { id: number; name: string }[]; is_root_company: boolean }
  position?: FinanceFiscalPositionDetail
}) {
  vi.stubGlobal('ref', ref)
  vi.stubGlobal('reactive', reactive)
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  vi.stubGlobal('useAccess', () => ({ can: () => true }))
  vi.stubGlobal('useMe', () => ({ me: ref(options.me) }))

  const selectItemsByTestId: Record<string, { value: string; label: string }[]> = {}
  const app = createSSRApp(FiscalPositionEditor, options.position ? { position: options.position } : {})
  const pass = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
  app.component('SharedUnsavedChanges', defineComponent({ setup: () => () => null }))
    .component('UForm', pass)
    .component('UAlert', pass)
    .component('UFormField', pass)
    .component('UInput', defineComponent({ setup: () => () => h('input') }))
    .component('SharedSubCard', pass)
    .component('SharedStatusBadge', defineComponent({ props: ['label'], setup: p => () => h('span', p.label) }))
    .component('SharedFormActions', pass)
    .component('UButton', defineComponent({ props: ['label'], setup: p => () => h('button', p.label) }))
    .component('USelect', defineComponent({
      props: ['items', 'dataTestid'],
      setup(props, { attrs }) {
        const testId = String(attrs['data-testid'] ?? props.dataTestid ?? '')
        selectItemsByTestId[testId] = (props.items ?? []) as { value: string; label: string }[]
        return () => h('select', { 'data-testid': testId })
      },
    }))
  await renderToString(app)
  return { selectItemsByTestId }
}

describe('FiscalPositionEditor tax pickers', () => {
  it('requests ancestor taxes only for source picker and scopes destination picker to owning branch', async () => {
    const branchPos: FinanceFiscalPositionDetail = {
      id: 30,
      name: 'وضع الفرع',
      active: true,
      company: { id: 2, name: 'الفرع' },
      auto_apply: false,
      protected: false,
      revision: 1,
      mappings: [
        {
          source: { id: ROOT_SALE_TAX.id, name: ROOT_SALE_TAX.name },
          destination: { id: BRANCH_DEST_TAX.id, name: BRANCH_DEST_TAX.name },
          protected: false,
        },
      ],
      member_taxes: [],
    }

    const { selectItemsByTestId } = await renderEditor({
      me: { company: { id: 2, name: 'الفرع' }, companies: [{ id: 2, name: 'الفرع' }], is_root_company: false },
      position: branchPos,
    })

    expect(taxQueryCalls).toEqual([
      { archived: 'false', include_ancestors: 'true', company_id: 2, limit: 100, offset: 0 },
      { archived: 'false', company_id: 2, limit: 100, offset: 0 },
    ])
    expect(selectItemsByTestId['finance-fpos-source-0']?.map(item => item.value)).toEqual(['101', '202'])
    expect(selectItemsByTestId['finance-fpos-dest-0']?.map(item => item.value)).toEqual(['202'])
  })

  it('scopes both pickers to the branch owner when an inherited root manager edits a branch position', async () => {
    const branchPos: FinanceFiscalPositionDetail = {
      id: 31,
      name: 'وضع فرع تحت المقر',
      active: true,
      company: { id: 2, name: 'الفرع' },
      auto_apply: false,
      protected: false,
      revision: 1,
      mappings: [
        {
          source: { id: ROOT_SALE_TAX.id, name: ROOT_SALE_TAX.name },
          destination: { id: BRANCH_DEST_TAX.id, name: BRANCH_DEST_TAX.name },
          protected: false,
        },
      ],
      member_taxes: [],
    }

    await renderEditor({
      me: {
        company: { id: 1, name: 'الشركة الأم' },
        companies: [{ id: 1, name: 'الشركة الأم' }, { id: 2, name: 'الفرع' }],
        is_root_company: true,
      },
      position: branchPos,
    })

    expect(taxQueryCalls).toEqual([
      { archived: 'false', include_ancestors: 'true', company_id: 2, limit: 100, offset: 0 },
      { archived: 'false', company_id: 2, limit: 100, offset: 0 },
    ])
  })
})
