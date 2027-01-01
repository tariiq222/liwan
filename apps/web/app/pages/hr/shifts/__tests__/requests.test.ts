import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'

const slotted = Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { slots }) => () => Vue.h('div', [slots.filters?.(), slots.default?.(), slots.footer?.()]),
})
const Segmented = Vue.defineComponent({
  inheritAttrs: false,
  emits: ['update:modelValue'],
  setup: (_, { attrs, emit }) => () => Vue.h('segmented', { ...attrs, choose: (value: string) => emit('update:modelValue', value) }),
})
const nothing = Vue.defineComponent({ inheritAttrs: false, setup: () => () => null })

function mount(query: Record<string, string> = {}) {
  const route = Vue.reactive({ path: '/hr/shifts/requests', query, hash: '' })
  const replace = vi.fn()
  let params!: Vue.Ref<Record<string, unknown>>
  const Page = loadShared(resolve(import.meta.dirname, '../requests.vue'), {
    modules: {
      '@/composables/useHrShifts': { HR_SHIFTS_PAGE_SIZE: 25 },
      '@/composables/useHrShiftRequests': {
        useHrShiftRequests: (asked: Vue.Ref<Record<string, unknown>>) => {
          params = asked
          return { data: Vue.ref({ items: [], total: 0 }), isLoading: Vue.ref(false), isFetching: Vue.ref(false), error: Vue.ref(null), refetch: () => undefined }
        },
      },
      '@/components/hr/shifts/ShiftRequestTable.vue': { __esModule: true, default: nothing },
    },
    globals: { useRoute: () => route, useRouter: () => ({ replace }) },
  })
  const app = hostRenderer.createApp(Page)
  const stubs = { SharedListPage: slotted, SharedListCard: slotted, SharedPageState: slotted, SharedSegmentedControl: Segmented, SharedListFooter: nothing, NuxtPage: nothing }
  for (const [name, stub] of Object.entries(stubs)) app.component(name, stub)
  const host = createHostNode()
  app.mount(host)
  const control = findNode(host, node => node.type === 'segmented')!
  return { replace, params: () => params.value, control }
}

describe('/hr/shifts/requests state filter', () => {
  it('offers all and the four states and lists every request by default', () => {
    const page = mount()
    expect((page.control.props.items as { value: string; label: string }[]).map(({ value, label }) => [value, label])).toEqual([
      ['all', 'hrShifts.filters.allStates'],
      ['pending', 'hrShifts.requests.state.pending'],
      ['applied', 'hrShifts.requests.state.applied'],
      ['rejected', 'hrShifts.requests.state.rejected'],
      ['withdrawn', 'hrShifts.requests.state.withdrawn'],
    ])
    expect(page.params().state).toBeUndefined()
  })

  it('asks the API for the state in the URL and ignores an unknown one', () => {
    expect(mount({ state: 'pending' }).params().state).toBe('pending')
    expect(mount({ state: 'withdrawn' }).params().state).toBe('withdrawn')
    expect(mount({ state: 'nonsense' }).params().state).toBeUndefined()
  })

  it('keeps the chosen state in the URL and returns to the first page', () => {
    const page = mount({ offset: '50' })
    const choose = page.control.props.choose as (value: string) => void
    choose('pending')
    expect(page.replace).toHaveBeenLastCalledWith({ query: { state: 'pending', offset: undefined }, hash: '' })
    choose('all')
    expect(page.replace).toHaveBeenLastCalledWith({ query: { state: undefined, offset: undefined }, hash: '' })
  })
})
