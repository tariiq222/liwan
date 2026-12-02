import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'

const filename = resolve(import.meta.dirname, '../MeetingProjectFilter.vue')

async function renderFilter(options: { loading?: boolean; error?: unknown; hideLabel?: boolean } = {}) {
  const refetch = vi.fn()
  let retryClick: (() => void) | undefined
  const SelectMenuStub = Vue.defineComponent({
    inheritAttrs: false,
    props: ['items'],
    setup(props, { attrs, slots }) {
      const items = props.items as unknown[]
      return () => Vue.h('div', { 'data-testid': 'select-menu', 'data-items': items.length, 'data-loading': attrs.loading ? 'true' : undefined }, [
        // Simulate real USelectMenu: `#empty` only renders when items is empty, while `#content-bottom` always renders.
        ...(items.length === 0 ? [Vue.h('div', { 'data-slot': 'empty' }, slots.empty?.())] : []),
        Vue.h('div', { 'data-slot': 'content-bottom' }, slots['content-bottom']?.()),
      ])
    },
  })
  const ButtonStub = Vue.defineComponent({
    inheritAttrs: false,
    setup(_, { attrs }) {
      if (attrs['data-testid'] === 'meeting-project-retry') retryClick = attrs.onClick as (() => void) | undefined
      return () => Vue.h('button', attrs, String(attrs.label ?? ''))
    },
  })
  const html = await renderShared(filename, { id: 'meeting-project', hideLabel: options.hideLabel ?? false }, {}, {
    globals: {
      useRecordPicker: () => ({
        available: Vue.computed(() => true),
        query: {
          data: Vue.ref([]),
          isLoading: Vue.ref(options.loading ?? false),
          error: Vue.ref(options.error ?? null),
          refetch,
        },
      }),
    },
    stubs: {
      ...DEFAULT_STUBS,
      UFormField: Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, slots.default?.()) }),
      USelectMenu: SelectMenuStub,
      UButton: ButtonStub,
    },
  })
  return { html, refetch, retryClick }
}

describe('MeetingProjectFilter', () => {
  it.each([false, true])('shows initial fetch error and retry in #content-bottom even while the default "all" item is present (hideLabel=%s)', async (hideLabel) => {
    const view = await renderFilter({ error: new Error('network'), hideLabel })
    expect(view.html).toContain('data-items="1"')
    expect(view.html).toContain('meetingsFilters.projectsError')
    expect(view.html).toContain('data-testid="meeting-project-retry"')
    expect(view.retryClick).toBeTypeOf('function')
    view.retryClick!()
    expect(view.refetch).toHaveBeenCalledOnce()
  })

  it('shows initial loading status in #content-bottom without disabling the select', async () => {
    const view = await renderFilter({ loading: true })
    expect(view.html).toContain('data-items="1"')
    expect(view.html).toContain('meetingsFilters.projectsLoading')
  })
})
