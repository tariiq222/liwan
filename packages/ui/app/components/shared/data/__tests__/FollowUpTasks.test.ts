import { defineComponent, h, ref as vueRef, type Component } from 'vue'
import { describe, expect, it } from 'vitest'
import { renderShared } from '../../../../../test/helpers/renderShared'

const section = defineComponent({ inheritAttrs: false, props: ['title'], setup: (props, { attrs, slots }) => () => h('section', { 'data-testid': attrs['data-testid'], 'data-title': props.title }, [slots.actions?.(), slots.default?.()]) })
const state = defineComponent({ props: ['empty', 'emptyText'], setup: (props, { slots }) => () => (props.empty ? h('p', props.emptyText as string) : h('div', slots.default?.())) })
const badge = defineComponent({ inheritAttrs: false, props: ['label'], setup: props => () => h('span', { 'data-badge': props.label }) })
const form = defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => h('form', { 'data-testid': attrs['data-testid'] }, slots.default?.()) })
const field = defineComponent({ props: ['description'], setup: (props, { slots }) => () => h('div', [props.description, slots.default?.()]) })
const stubs: Record<string, Component> = { SharedRecordSection: section, SharedPageState: state, SharedStatusBadge: badge, UForm: form, UFormField: field }
const task = { id: 5, name: 'اتصال متابعة', state: 'open', priority: 'high', date_deadline: '2026-11-20T09:00:00Z', assignees: [{ name: 'سعد' }, { name: 'منى' }], href: '/my-tasks/5' }
const base = { title: 'المهام', emptyText: 'لا مهام', assigneesHint: 'تُسند إلى المسؤول', testId: 'x-task', tasks: [task], total: 1, canWrite: true }

function render(props: Record<string, unknown> = {}, open = false) {
  // The first `ref` of the card is its `adding` flag: starting it open stands in for a click on the add button.
  let refs = 0
  const ref = ((value: unknown) => vueRef(refs++ === 0 && open ? true : value)) as typeof vueRef
  return renderShared('FollowUpTasks', { ...base, ...props }, { assignees: (slot: { id: string }) => h('i', { 'data-picker': slot.id }) } as never, {
    globals: { ref },
    messages: { 'states.listSeparator': '، ', 'followUpTasks.due': 'الموعد: {date}', 'followUpTasks.count': '{shown} من {total}' },
    modules: { '../../../composables/calendarDate': { formatCalendarDate: (value: string) => value.slice(0, 10) } },
    stubs,
  })
}

describe('SharedFollowUpTasks', () => {
  it('names the section and lists each task with its state, priority, deadline and assignees', async () => {
    const html = await render()
    expect(html).toContain('data-testid="x-tasks"')
    expect(html).toContain('data-title="المهام"')
    expect(html).toContain('to="/my-tasks/5"')
    expect(html).toContain('data-badge="followUpTasks.state.open"')
    expect(html).toContain('followUpTasks.priority.high')
    expect(html).toContain('الموعد: 2026-11-20')
    expect(html).toContain('سعد، منى')
  })

  it('offers the add button only to a writer and shows the given empty text', async () => {
    expect(await render()).toContain('data-testid="x-task-add"')
    const reader = await render({ canWrite: false, tasks: [], total: 0 })
    expect(reader).not.toContain('x-task-add')
    expect(reader).toContain('لا مهام')
  })

  it('opens the form in place of the add button, with the hint, the picker slot and the form error', async () => {
    const html = await render({ formError: 'تعذّر الحفظ' }, true)
    expect(html).toContain('data-testid="x-task-form"')
    expect(html).not.toContain('x-task-add')
    expect(html).toContain('تُسند إلى المسؤول')
    expect(html).toContain('data-picker="x-task-assignees"')
    expect(html).toContain('تعذّر الحفظ')
    expect(await render({ canWrite: false }, true)).not.toContain('x-task-form')
  })

  it('says how many are shown when the list is cut', async () => {
    expect(await render({ total: 60 })).toContain('1 من 60')
    expect(await render()).not.toContain('1 من 1')
  })
})
