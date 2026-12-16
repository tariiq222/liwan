import type { FinanceSettings, FinanceSettingsPatch } from '@liwan/contracts'
import { afterEach, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import FinanceLockedPeriodCard from '../FinanceLockedPeriodCard.vue'

vi.mock('@/composables/useApi', () => import('../../../../composables/useApi'))
vi.mock('@/utils/formFeedback', () => import('../../../../utils/formFeedback'))
const save = vi.hoisted(() => vi.fn())
vi.mock('@/composables/finance/useFinanceSettings', () => ({
  useSaveFinanceSettings: () => ({ mutateAsync: save, isPending: ref(false) }),
}))

const settings: FinanceSettings = {
  modules: { assets: true, budgets: true, analytic: true, multi_currency: false, recurring: false, cheques: false, approvals: false },
  statement_locked_lines: 'refuse_file', locked_depreciation: 'carry_forward', locked_bill_date: 'first_open_period', can_manage: true, revision: 4,
}

afterEach(() => {
  save.mockReset()
  vi.unstubAllGlobals()
})

async function renderCard(canEdit: boolean, hydrated = true) {
  const controls = new Map<unknown, (value: string) => Promise<void>>()
  vi.stubGlobal('ref', ref)
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('useHydrated', () => ref(hydrated))
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  const app = createSSRApp(FinanceLockedPeriodCard, { settings: { ...settings, can_manage: canEdit }, canEdit, reloadSettings: async () => settings })
  const pass = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
  app.component('SharedSettingsList', pass).component('SharedSettingRow', pass)
  app.component('USelect', defineComponent({
    props: ['modelValue', 'disabled'],
    setup: (props, { attrs }) => {
      controls.set(props.modelValue, attrs['onUpdate:modelValue'] as (value: string) => Promise<void>)
      return () => h('button', { disabled: props.disabled }, String(props.modelValue))
    },
  }))
  return { html: await renderToString(app), controls }
}

it.each([
  ['carry_forward', { locked_depreciation: 'refuse', revision: 4 }],
  ['first_open_period', { locked_bill_date: 'refuse', revision: 4 }],
] satisfies Array<[string, FinanceSettingsPatch]>)('saves only the changed %s policy and its revision', async (value, patch) => {
  const { controls } = await renderCard(true)
  const select = controls.get(value)!
  await select(value)
  expect(save).not.toHaveBeenCalled()
  await select('refuse')
  expect(save).toHaveBeenCalledExactlyOnceWith(patch)
})

it.each([[false, true], [true, false]])('shows disabled policies and cannot write (canEdit=%s, hydrated=%s)', async (canEdit, hydrated) => {
  const { html, controls } = await renderCard(canEdit, hydrated)
  expect(html).toMatch(/<button\b[^>]*\sdisabled(?:\s[^>]*)?>carry_forward<\/button>/)
  expect(html).toMatch(/<button\b[^>]*\sdisabled(?:\s[^>]*)?>first_open_period<\/button>/)
  for (const select of controls.values()) await select('refuse')
  expect(save).not.toHaveBeenCalled()
})
