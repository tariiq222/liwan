import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { renderShared } from '../../../../../test/helpers/renderShared'

const USelect = Vue.defineComponent({
  inheritAttrs: false,
  props: ['modelValue', 'items', 'disabled'],
  setup: (props, { attrs }) => () => Vue.h('select', { ...attrs, value: props.modelValue, disabled: props.disabled }, (props.items as string[]).map(item => Vue.h('option', item))),
})
const render = async (props: Record<string, unknown>, hydrated = true) => {
  const html = await renderShared('TimeSelect', props, {}, { stubs: { USelect }, hydrated })
  return { html, times: [...html.matchAll(/<option>([^<]*)<\/option>/g)].map(match => match[1]) }
}

describe('SharedTimeSelect', () => {
  it('offers the whole day in steps of 15 minutes', async () => {
    const { times } = await render({ modelValue: '09:00' })
    expect(times).toHaveLength(96)
    expect([times[0], times[1], times.at(-1)]).toEqual(['00:00', '00:15', '23:45'])
  })

  it.each(['08:10', '24:00'])('keeps a stored %s selectable, in its place', async (stored) => {
    const { html, times } = await render({ modelValue: stored })
    expect(times).toHaveLength(97)
    expect(times).toEqual([...times].sort())
    expect(times).toContain(stored)
    expect(html).toContain(`value="${stored}"`)
  })

  it('offers the end of the day for a closing time only', async () => {
    const { times } = await render({ modelValue: '17:00', closing: true })
    expect(times).toHaveLength(97)
    expect(times.at(-1)).toBe('24:00')
    expect((await render({ modelValue: '24:00', closing: true })).times).toEqual(times)
    expect((await render({ modelValue: '08:10', closing: true })).times.slice(-1)).toEqual(['24:00'])
  })

  it('reads left to right, and waits for hydration', async () => {
    expect((await render({ modelValue: '09:00' })).html).toContain('dir="ltr"')
    expect((await render({ modelValue: '09:00' }, false)).html).toMatch(/<select[^>]* disabled/)
    expect((await render({ modelValue: '09:00' })).html).not.toMatch(/<select[^>]* disabled/)
  })
})
