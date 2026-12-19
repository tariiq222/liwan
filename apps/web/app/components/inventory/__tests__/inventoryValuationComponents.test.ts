import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import * as Vue from 'vue'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import { InventoryClosingBlockerSchema, InventoryCostMethodSchema, InventoryStockAccountSchema, InventoryValuationSchema } from '@liwan/contracts'
import * as inventoryFormat from '../../../composables/inventory/inventoryFormat'
import * as inventoryErrors from '../../../composables/inventory/inventoryErrors'
import * as inventoryPaths from '../../../composables/inventory/inventoryPaths'
import ar from '../../../../i18n/locales/ar/inventory.json'
import en from '../../../../i18n/locales/en/inventory.json'

const link = Vue.defineComponent({ inheritAttrs: false, props: ['to'], setup: (props, { attrs, slots }) => () => Vue.h('a', { href: props.to, 'data-testid': attrs['data-testid'] }, slots.default?.()) })
const card = Vue.defineComponent({ inheritAttrs: false, props: ['title', 'canEdit'], setup: (props, { attrs, slots }) => () => Vue.h('section', { 'data-testid': attrs['data-testid'] ?? attrs.id, 'data-can-edit': String(props.canEdit) }, [props.title, slots.default?.()]) })
const field = Vue.defineComponent({ props: ['label'], setup: (props, { slots }) => () => Vue.h('div', [props.label, slots.default?.()]) })
const option = Vue.defineComponent({
  props: ['options', 'disabled'],
  setup: (props, { attrs }) => () => Vue.h('div', { 'data-testid': attrs['data-testid'], 'data-disabled': String(props.disabled) }, (props.options as { value: string }[]).map(item => Vue.h('i', { 'data-option': item.value }))),
})
const tile = Vue.defineComponent({ inheritAttrs: false, props: ['label', 'value'], setup: (props, { attrs }) => () => Vue.h('div', { 'data-testid': attrs['data-testid'] }, `${props.label}=${props.value}`) })
const table = Vue.defineComponent({
  props: ['rows'],
  setup: (props, { slots }) => () => Vue.h('div', (props.rows as { account: { id: number } }[]).map(row => Vue.h('p', { 'data-row': row.account.id }, [slots['account-cell']?.({ row: { original: row } }), slots['debit-cell']?.({ row: { original: row } })]))),
})
const pass = (tag: string) => Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h(tag, attrs, slots.default?.()) })
const alert = Vue.defineComponent({ inheritAttrs: false, props: ['title'], setup: (props, { attrs, slots }) => () => Vue.h('div', { 'data-testid': attrs['data-testid'] }, [props.title, slots.description?.()]) })

const LINES = [
  { account: { id: 41, code: '131100', name: 'تقييم المخزون' }, debit: 1250, credit: 0 },
  { account: { id: 42, code: '131200', name: 'فروقات المخزون' }, debit: 0, credit: 1250 },
]
const PREVIEW = { date: '2026-12-19', lines: LINES, totals: { debit: 1250, credit: 1250 }, digest: 'abc', blockers: [] as string[] }
const stubs = {
  NuxtLink: link, SharedMetricTile: tile, SharedDataTable: table, SharedListCard: pass('section'), UAlert: alert, SharedSettingsCard: card, UFormField: field, SharedOptionCards: option,
  SharedEmptyState: Vue.defineComponent({ props: ['title'], setup: props => () => Vue.h('p', { 'data-empty': '' }, props.title) }),
}
const messages: Record<string, string> = Object.fromEntries(InventoryClosingBlockerSchema.options.map(code => [`inventory.valuation.blockers.${code}`, `blocker-${code}`]))

const renderPreview = (props: Record<string, unknown>) => renderShared(resolve(import.meta.dirname, '../InventoryClosingPreview.vue'), props, {}, {
  messages, stubs, modules: { '@/composables/inventory/inventoryFormat': inventoryFormat },
})

describe('InventoryClosingPreview', () => {
  it('shows both totals and one row per account, with Latin digits', async () => {
    const html = await renderPreview({ preview: PREVIEW })
    expect(html).toContain('data-testid="inventory-closing-debit"')
    expect(html).toContain('=1,250.00')
    expect(html).toContain('data-row="41"')
    expect(html).toContain('data-row="42"')
    expect(html).toContain('تقييم المخزون')
    expect(html).not.toContain('inventory-closing-blockers')
  })

  it('lists every blocker in its own words and still shows what would be posted', async () => {
    const html = await renderPreview({ preview: { ...PREVIEW, blockers: ['period_locked', 'stock_accounts_missing'] } })
    expect(html).toContain('data-testid="inventory-closing-blockers"')
    expect(html).toContain('blocker-period_locked')
    expect(html).toContain('blocker-stock_accounts_missing')
    expect(html).toContain('data-row="41"')
  })

  it('says the books agree when there is nothing to post and nothing blocks', async () => {
    const html = await renderPreview({ preview: { ...PREVIEW, lines: [], totals: { debit: 0, credit: 0 } } })
    expect(html).toContain('data-empty')
    expect(html).not.toContain('data-row')
    // A blocker alone explains an empty preview: no empty-state line repeats it.
    const blocked = await renderPreview({ preview: { ...PREVIEW, lines: [], totals: { debit: 0, credit: 0 }, blockers: ['nothing_to_close'] } })
    expect(blocked).not.toContain('data-empty')
    expect(blocked).toContain('blocker-nothing_to_close')
  })
})

const renderActions = (props: Record<string, unknown>, hydrated = true) => renderShared(resolve(import.meta.dirname, '../InventoryClosingActions.vue'), props, {}, {
  hydrated,
  messages: { 'inventory.valuation.postHint': 'hint-post', 'inventory.valuation.postForbidden': 'hint-forbidden', 'inventory.valuation.post': 'post-label' },
  stubs,
  modules: {
    '@/composables/useApi': { ApiError: class extends Error {} },
    '@/composables/inventory/inventoryErrors': inventoryErrors,
    '@/composables/inventory/inventoryFormat': inventoryFormat,
    '@/composables/inventory/inventoryPaths': inventoryPaths,
    '@/composables/inventory/useInventoryValuation': { usePostInventoryClosing: () => ({ mutateAsync: async () => ({}), isPending: Vue.ref(false) }) },
    '@/utils/formFeedback': { saveErrorMessage: () => 'failed' },
  },
})
const postButton = (html: string) => html.match(/<button[^>]*data-testid="inventory-closing-post"[^>]*>/)?.[0] ?? ''

describe('InventoryClosingActions', () => {
  it('lets a closer post a current preview that has lines and no blocker', async () => {
    const html = await renderActions({ preview: PREVIEW, canClose: true, current: true })
    expect(postButton(html)).not.toContain('disabled')
    expect(html).toContain('hint-post')
    expect(html).not.toContain('inventory-closing-result')
  })

  it.each([
    ['a reader', { canClose: false, current: true }],
    ['a preview still being read again', { canClose: true, current: false }],
    ['a preview with a blocker', { canClose: true, current: true, preview: { ...PREVIEW, blockers: ['period_locked'] } }],
    ['a preview with no lines', { canClose: true, current: true, preview: { ...PREVIEW, lines: [] } }],
  ])('keeps the button off for %s', async (_name, props) => {
    const html = await renderActions({ preview: PREVIEW, ...props })
    expect(postButton(html)).toContain('disabled')
  })

  it('says why a reader cannot post, and waits for hydration', async () => {
    expect(await renderActions({ preview: PREVIEW, canClose: false, current: true })).toContain('hint-forbidden')
    expect(postButton(await renderActions({ preview: PREVIEW, canClose: true, current: true }, false))).toContain('disabled')
  })
})

const renderCard = (props: Record<string, unknown>) => renderShared(resolve(import.meta.dirname, '../InventoryValuationCard.vue'), props, {}, {
  hydrated: true,
  messages: { 'inventory.settings.valuation.noDeliveries': 'warn-deliveries', 'inventory.settings.costMethod.standardNote': 'note-standard' },
  stubs,
  modules: {
    '@/composables/useApi': { ApiError: class extends Error {} },
    '@/composables/settings/useSettingsForm': {
      useSettingsForm: () => ({ draft: Vue.ref({ valuation: 'periodic', cost_method: 'standard' }), state: Vue.ref({ saving: false, reloading: false, message: '' }), save: () => {}, revert: () => {}, reload: () => {} }),
    },
    '@/composables/inventory/inventoryErrors': inventoryErrors,
    '@/composables/inventory/inventoryPaths': inventoryPaths,
    '@/composables/inventory/useInventorySettings': { useSaveInventorySettings: () => ({ mutateAsync: async () => ({}) }) },
  },
})
const settings = { negative_stock: 'block', revision: 1, can_manage: true, valuation: 'periodic', cost_method: 'standard', can_manage_valuation: true }
const state = { valuation: 'periodic', cost_method: 'standard', readiness: { ready: true, missing: [] }, deliveries_enabled: true, in_use: { stock_on_hand: 0, open_period_moves: 0 }, closing: { last_date: null, due: false, lines: 0, total_debit: 0 }, can_close: true }

describe('InventoryValuationCard', () => {
  it('offers both valuations and the three cost methods, and is read only for a caller who cannot manage them', async () => {
    const editable = await renderCard({ settings, state, canEdit: true, reloadSettings: async () => settings })
    for (const value of ['periodic', 'real_time', 'standard', 'average', 'fifo']) expect(editable).toContain(`data-option="${value}"`)
    expect(editable).toContain('data-testid="inventory-valuation" data-disabled="false"')
    expect(editable).toContain('data-testid="inventory-cost-method" data-disabled="false"')
    const readOnly = await renderCard({ settings, state, canEdit: false, reloadSettings: async () => settings })
    expect(readOnly).toContain('data-testid="inventory-valuation" data-disabled="true"')
    expect(readOnly).toContain('data-testid="inventory-cost-method" data-disabled="true"')
  })

  it('warns that sales do not reduce stock only while deliveries are off, and says standard cost is not entered yet', async () => {
    expect(await renderCard({ settings, state, canEdit: true, reloadSettings: async () => settings })).not.toContain('warn-deliveries')
    const off = await renderCard({ settings, state: { ...state, deliveries_enabled: false }, canEdit: true, reloadSettings: async () => settings })
    expect(off).toContain('warn-deliveries')
    expect(off).toContain('note-standard')
    expect(await renderCard({ settings, canEdit: true, reloadSettings: async () => settings })).not.toContain('warn-deliveries')
  })
})

// Every value the server can send has a word in both languages, so a new one fails here and not as a raw key on a page.
const at = (tree: unknown, path: string) => path.split('.').reduce<unknown>((node, key) => (node as Record<string, unknown> | undefined)?.[key], tree)
const missing = (tree: unknown, locale: string, paths: string[]) => paths.filter(path => typeof at(tree, path) !== 'string' || at(tree, path) === '').map(path => `${locale}: ${path}`)

describe('the valuation strings', () => {
  it('has a word for every choice, blocker, stock account and refusal, in both languages', () => {
    const paths = [
      ...InventoryValuationSchema.options.flatMap(value => [`settings.valuation.${value}`, `settings.valuation.${value}Hint`]),
      ...InventoryCostMethodSchema.options.flatMap(value => [`settings.costMethod.${value}`, `settings.costMethod.${value}Hint`]),
      ...InventoryStockAccountSchema.options.map(value => `settings.valuation.accounts.${value}`),
      ...InventoryClosingBlockerSchema.options.map(value => `valuation.blockers.${value}`),
      ...['valuationInUse', 'stockAccountsMissing', 'closingChanged', 'nothingToClose', 'periodLocked'].map(value => `errors.${value}`),
      'settings.valuation.title', 'settings.valuation.hint', 'settings.valuation.noDeliveries', 'settings.valuation.inUseTitle', 'settings.valuation.closingLink',
      'settings.costMethod.title', 'settings.costMethod.hint', 'settings.costMethod.standardNote',
      ...['title', 'description', 'forbidden', 'notReady', 'confirmTitle', 'confirmBody', 'post', 'postHint', 'postForbidden', 'posted.title', 'posted.open', 'state.dueYes', 'state.dueNo'].map(value => `valuation.${value}`),
    ]
    expect([...missing(ar.inventory, 'ar', paths), ...missing(en.inventory, 'en', paths)]).toEqual([])
  })

  it('uses no em dash', () => {
    for (const tree of [ar.inventory.valuation, en.inventory.valuation, ar.inventory.settings.valuation, en.inventory.settings.valuation, ar.inventory.settings.costMethod, en.inventory.settings.costMethod]) expect(JSON.stringify(tree)).not.toContain('—')
  })
})
