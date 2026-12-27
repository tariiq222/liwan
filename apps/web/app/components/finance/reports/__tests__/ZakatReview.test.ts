import { afterEach, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, reactive, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import ZakatReview from '../ZakatReview.vue'
vi.mock('@/composables/finance/useFinanceZakat', () => ({ useReviewZakat: () => ({ isPending: ref(false) }) }))
afterEach(() => vi.unstubAllGlobals())

async function render(target: 'all' | 'posted') {
  for (const [key, value] of Object.entries({ computed, reactive, ref })) vi.stubGlobal(key, value)
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useAccess', () => ({ can: () => true }))
  const app = createSSRApp(ZakatReview, { report: { target_move: target, status: 'management_information', review: null } as any })
  for (const name of ['SharedStatusBadge', 'UAlert', 'UForm', 'UFormField', 'UInput']) app.component(name, { render: () => null })
  app.component('UButton', defineComponent({ props: ['label'], setup: (props, { attrs }) => () => h('button', attrs, props.label) }))
  return renderToString(app)
}

it('offers review only for the posted computation that the review endpoint fingerprints', async () => {
  expect(await render('posted')).toContain('finance-zakat-review-open')
  const all = await render('all')
  expect(all).not.toContain('finance-zakat-review-open')
  expect(all).toContain('financeReports.zakat.reviewPostedOnly')
})
