import * as Vue from 'vue'
import { refDebounced } from '@vueuse/core'
import { describe, expect, it, vi } from 'vitest'
import { load } from '../../../pages/documents/__tests__/helpers'

async function open(props: Record<string, unknown> = {}) {
  const data = Vue.ref({ items: [{ id: 7, name: 'سارة' }], total: 1 })
  const error = Vue.ref<unknown>(null)
  const loading = Vue.ref(false)
  const refetch = vi.fn()
  let query: (() => string) | undefined
  const input = Vue.reactive({ selected: [] as { id: number; name: string }[], disabled: false, ...props })
  const bindings = {
    refDebounced,
    useChatRecipients: (q: () => string) => {
      query = q
      return { data, error, isLoading: loading, isFetching: loading, refetch }
    },
  }
  const view = await load('app/components/chat/ChatRecipientPicker.vue', input, true, { bindings })
  const menu = async () => (await view.rendered()).find(node => node.name === 'USelectMenu')!
  return { view, input, data, error, refetch, menu, query: () => query?.() }
}

describe('ChatRecipientPicker', () => {
  it('searches eligible users after a pause and keeps the selected names', async () => {
    vi.useFakeTimers()
    const { view, input, data, menu, query } = await open({ multiple: true })
    try {
      expect((await menu()).props.items).toEqual([{ value: 7, label: 'سارة' }])
      ;(await menu()).props['onUpdate:modelValue']([7])
      expect(view.emit).toHaveBeenLastCalledWith('update:selected', [{ id: 7, name: 'سارة' }])
      input.selected = [{ id: 7, name: 'سارة' }]
      view.state.recipientQ.value = '  عمر  '
      await Vue.nextTick()
      expect((await menu()).props.items).toEqual([{ value: 7, label: 'سارة' }])
      await vi.advanceTimersByTimeAsync(250)
      expect(query()).toBe('عمر')
      data.value = { items: [{ id: 9, name: 'عمر' }], total: 1 }
      expect((await menu()).props.items).toEqual([{ value: 7, label: 'سارة' }, { value: 9, label: 'عمر' }])
      ;(await menu()).props['onUpdate:modelValue']([7, 9])
      expect(view.emit).toHaveBeenLastCalledWith('update:selected', [{ id: 7, name: 'سارة' }, { id: 9, name: 'عمر' }])
    } finally { view.stop(); vi.useRealTimers() }
  })

  it('keeps a pick when choosing it resets the search term while the next fetch is pending', async () => {
    vi.useFakeTimers()
    const { view, menu } = await open({ multiple: true })
    try {
      view.state.recipientQ.value = 'سارة'
      await vi.advanceTimersByTimeAsync(250)
      // The menu clears its search box before it reports the new value.
      view.state.recipientQ.value = ''
      ;(await menu()).props['onUpdate:modelValue']([7])
      expect(view.emit).toHaveBeenLastCalledWith('update:selected', [{ id: 7, name: 'سارة' }])
    } finally { view.stop(); vi.useRealTimers() }
  })

  it('leaves out the excluded users', async () => {
    const { view, menu } = await open({ excludeIds: [7] })
    expect((await menu()).props.items).toEqual([])
    view.stop()
  })

  it('surfaces a failed search with retry and never offers its stale results', async () => {
    const { view, error, refetch, menu } = await open()
    error.value = new Error('forbidden')
    const nodes = await view.rendered()
    expect(nodes.find(node => node.name === 'UAlert')?.props.title).toBe('chat.recipientsLoadFailed')
    expect((await menu()).props.items).toEqual([])
    view.stop()
    expect(refetch).not.toHaveBeenCalled()
  })

  it('stays disabled until hydrated and while the parent says so', async () => {
    const { view, menu } = await open()
    expect((await menu()).props.disabled).toBe(false)
    view.hydrated.value = false
    expect((await menu()).props.disabled).toBe(true)
    view.stop()
    const pending = await open({ disabled: true })
    expect((await pending.menu()).props.disabled).toBe(true)
    pending.view.stop()
  })
})
