import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'

const file = resolve(import.meta.dirname, '../HomeFocus.vue')
const dir = (name: string) => resolve(import.meta.dirname, '..', name)
const NuxtLink = Vue.defineComponent({ inheritAttrs: false, props: { to: { type: String, default: '' } }, setup: (props, { attrs, slots }) => () => Vue.h('a', { ...attrs, href: props.to }, slots.default?.()) })
const UButton = Vue.defineComponent({ inheritAttrs: false, props: { to: { type: String, default: '' }, label: { type: String, default: '' } }, setup: (props, { attrs }) => () => Vue.h(props.to ? 'a' : 'button', { ...attrs, href: props.to || undefined }, props.label) })
const UBadge = Vue.defineComponent({ inheritAttrs: false, props: { label: { type: String, default: '' } }, setup: (props, { attrs }) => () => Vue.h('span', attrs, props.label) })
const messages = {
  'home.focus': 'ابدأ بالأهم', 'home.focusSubtitle': 'مرتبة حسب الاستعجال', 'home.viewAll': 'عرض الكل', 'home.focusEmpty': 'لا شيء عاجل الآن.',
  'nav.myTasks': 'مهامي', 'app.loading': 'جارٍ التحميل',
}
const row = (id: number, tone: 'urgent' | 'normal' = 'normal') => ({ id: `r${id}`, label: `بند ${id}`, to: `/x/${id}`, tone, module: 'tasks', work: 'execute' })
const ErrorState = (retry: (callback: () => void) => void) => Vue.defineComponent({ emits: ['retry'], setup: (_, { attrs, emit }) => { retry(() => emit('retry')); return () => Vue.h('div', { ...attrs, role: 'alert' }, 'error') } })

// `settled` is the progressive signal: the list draws once the first provider answers, while `pending` stays true
// until every provider has. A test that only names `pending` means «nothing has answered yet».
function options({ available = true, pending = false, settled, failed = false, refetch = vi.fn(), retry = (_callback: () => void) => {}, rows = [] as ReturnType<typeof row>[] }: {
  available?: boolean
  pending?: boolean
  /** Defaults to the inverse of `pending`: a test that only names `pending` means «nothing has answered yet». */
  settled?: boolean
  failed?: boolean
  refetch?: () => unknown
  retry?: (callback: () => void) => void
  rows?: ReturnType<typeof row>[]
} = {}) {
  const hasAnswered = settled ?? !pending
  const stubs = {
    ...DEFAULT_STUBS, NuxtLink, UButton, UBadge,
    SharedErrorState: ErrorState(retry),
    SharedEmptyState: Vue.defineComponent({ props: { title: String, bordered: Boolean }, setup: (props, { attrs }) => () => Vue.h('div', { ...attrs, 'data-bordered': props.bordered ? 'true' : undefined }, props.title) }),
    SharedSaduLoader: Vue.defineComponent({ setup: (_, { attrs }) => () => Vue.h('span', attrs) }),
  }
  const load = (name: string) => ({ __esModule: true, default: loadShared(dir(name), { messages, stubs, globals: { ref: Vue.ref } }) })
  return {
    messages, stubs,
    modules: {
      '@/components/home/HomeFocusCard.vue': load('HomeFocusCard.vue'),
      '@/components/home/HomeFocusSkeleton.vue': load('HomeFocusSkeleton.vue'),
      '@/components/home/HomeSection.vue': load('HomeSection.vue'),
      '@/composables/nav/shellModules': { shellModuleList: () => [{ id: 'tasks', labelKey: 'nav.myTasks', icon: 'i-lucide-check-square' }] },
      '@/composables/useMyWork': { useMyWork: () => ({ available: Vue.computed(() => available), pending: Vue.computed(() => pending), settled: Vue.computed(() => hasAnswered), failed: Vue.computed(() => failed), refetch, rows: Vue.computed(() => rows) }) },
    },
  }
}
const render = (setup = {}) => renderShared(file, {}, {}, options(setup))

describe('HomeFocus', () => {
  it('shows failure instead of an empty success and retries the work providers', async () => {
    const refetch = vi.fn()
    let retry!: () => void
    const html = await render({ failed: true, refetch, retry: (callback: () => void) => { retry = callback } })
    expect(html).toContain('home-focus-error')
    expect(html).not.toContain('home-focus-empty')
    retry()
    expect(refetch).toHaveBeenCalledTimes(1)
  })

  it('draws a row per item in the order it gets them, in a labelled list, with a link to the whole work page', async () => {
    const html = await render({ rows: [row(1, 'urgent'), row(2), row(3), row(4)] })
    expect(html).toContain('ابدأ بالأهم')
    expect(html).toContain('مرتبة حسب الاستعجال')
    expect(html.match(/data-testid="home-focus-card"/g)).toHaveLength(4)
    expect(html.indexOf('بند 1')).toBeLessThan(html.indexOf('بند 2'))
    expect(html).toContain('مهامي')
    expect(html).toMatch(/<ul[^>]*aria-label="ابدأ بالأهم"/)
    expect(html).toMatch(/href="\/work"[^>]*>عرض الكل</)
  })

  it('caps the list at five rows', async () => {
    const html = await render({ rows: Array.from({ length: 20 }, (_, index) => row(index + 1)) })
    expect(html.match(/data-testid="home-focus-card"/g)).toHaveLength(5)
    expect(html).not.toContain('بند 6')
  })

  it('has no scroll arrows', async () => {
    const html = await render({ rows: [row(1)] })
    expect(html).not.toContain('home-focus-previous')
    expect(html).not.toContain('home-focus-next')
    expect(html).not.toContain('<button')
  })

  it('says so when there is nothing to start with, and shows a skeleton while loading', async () => {
    const empty = await render({ rows: [] })
    expect(empty).toContain('لا شيء عاجل الآن.')
    expect(empty).toContain('data-bordered="true"')
    const loading = await render({ pending: true })
    expect(loading).toContain('home-focus-skeleton')
    expect(loading).not.toContain('home-focus-empty')
    // When the fastest provider settles with 0 rows while slower providers are still loading, keep the skeleton instead of flashing empty.
    const partialEmpty = await render({ settled: true, pending: true, rows: [] })
    expect(partialEmpty).toContain('home-focus-skeleton')
    expect(partialEmpty).not.toContain('home-focus-empty')
    // When rows have arrived while slower providers are still pending, show arrived rows + subtle loading-more indicator.
    const partialRows = await render({ settled: true, pending: true, rows: [row(1)] })
    expect(partialRows).toContain('home-focus-list')
    expect(partialRows).toContain('home-focus-loading-more')
  })

  it('is hidden when the user has no work page', async () => {
    expect(await render({ available: false, rows: [row(1)] })).not.toContain('home-focus')
  })
})
