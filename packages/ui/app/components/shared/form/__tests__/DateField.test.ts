import { injectCalendarRootContext, CalendarRoot } from 'reka-ui'
import { CalendarDate } from '@internationalized/date'
import { afterEach, describe, expect, it } from 'vitest'
import * as Vue from 'vue'
import * as calendarDate from '../../../../composables/calendarDate'
import { findNode, hostRenderer, createHostNode, type HostApp, type HostNode } from '../../../../../test/helpers/hostRenderer'
import { loadShared } from '../../../../../test/helpers/renderShared'

// The day grid is reka's own: UCalendar forwards its props to CalendarRoot, so the real deselect rule runs here.
const PickDay = Vue.defineComponent({
  setup() {
    const calendar = injectCalendarRootContext()
    return () => Vue.h('button', { 'data-day': true, onClick: () => calendar.onDateChange(new CalendarDate(2026, 9, 13)) })
  },
})
const UCalendar = Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs }) => () => Vue.h(CalendarRoot, attrs, { default: () => Vue.h(PickDay) }),
})
const UPopover = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', [slots.default?.(), slots.content?.()]) })
const UButton = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('button', attrs) })

const noop = () => undefined
const formField = { useFormField: () => ({ ariaAttrs: Vue.ref(), emitFormBlur: noop, emitFormChange: noop, emitFormFocus: noop, emitFormInput: noop }) }

const apps: HostApp[] = []
afterEach(() => {
  for (const app of apps.splice(0)) app.unmount()
})

async function mount() {
  const DateField = loadShared('DateField', { modules: { '../../../composables/calendarDate': calendarDate, '@nuxt/ui/composables': formField } })
  const emitted: (string | null)[] = []
  const app = hostRenderer.createApp({ render: () => Vue.h(DateField, { modelValue: '2026-09-13', 'onUpdate:modelValue': (value: string | null) => emitted.push(value) }) })
  app.component('UPopover', UPopover)
  app.component('UCalendar', UCalendar)
  app.component('UButton', UButton)
  const root = createHostNode()
  app.mount(root)
  apps.push(app)
  await Vue.nextTick()
  const click = async (matches: (node: HostNode) => boolean) => {
    const node = findNode(root, matches)
    expect(node).toBeDefined()
    ;(node!.props.onClick as () => void)()
    await Vue.nextTick()
  }
  return { emitted, click }
}

describe('SharedDateField', () => {
  it('keeps the date when the selected day is clicked again', async () => {
    const { emitted, click } = await mount()
    await click(node => node.props['data-day'] === true)
    expect(emitted).not.toContain(null)
  })

  it('empties the date from its clear button', async () => {
    const { emitted, click } = await mount()
    await click(node => node.props['aria-label'] === 'app.clearDate')
    expect(emitted).toEqual([null])
  })
})
