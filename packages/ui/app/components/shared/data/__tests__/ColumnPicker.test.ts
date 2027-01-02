import { defineComponent, h, type Component } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { renderShared } from '../../../../../test/helpers/renderShared'

const CHOICES = [
  { id: 'name', label: 'Name', locked: true, visible: true },
  { id: 'department', label: 'Department', visible: true },
  { id: 'email', label: 'Email', defaultHidden: true, visible: false },
]

const PopoverStub = defineComponent({ setup: (_, { slots }) => () => h('div', [slots.default?.(), slots.content?.()]) })

/** Draws each checkbox as an input and keeps its update handler by label, so a test can tick it. */
function checkboxes() {
  const updates = new Map<string, (value: boolean) => void>()
  const UCheckbox = defineComponent({
    inheritAttrs: false,
    props: { label: String, modelValue: Boolean, disabled: Boolean },
    emits: ['update:modelValue'],
    setup(props, { attrs, slots, emit }) {
      updates.set(props.label!, value => emit('update:modelValue', value))
      return () => h('label', [
        h('input', { type: 'checkbox', checked: props.modelValue, disabled: props.disabled, 'aria-describedby': attrs['aria-describedby'] }),
        props.label,
        slots.description?.(),
      ])
    },
  })
  return { updates, UCheckbox: UCheckbox as Component }
}

function render(props: Record<string, unknown> = {}, hydrated = true) {
  const { updates, UCheckbox } = checkboxes()
  const html = renderShared('ColumnPicker', { choices: CHOICES, ...props }, {}, { hydrated, stubs: { UPopover: PopoverStub as Component, UCheckbox } })
  return { html, updates }
}

const inputs = (html: string) => html.match(/<input[^>]*>/g) ?? []

describe('SharedColumnPicker', () => {
  it('draws one labelled checkbox per choice, ticked as the column is visible', async () => {
    const html = await render().html
    expect(inputs(html)).toHaveLength(3)
    expect(inputs(html).map(input => / checked/.test(input))).toEqual([true, true, false])
    for (const { label } of CHOICES) expect(html).toContain(label)
  })

  it('keeps a locked choice ticked and disabled, and says why', async () => {
    const html = await render().html
    const [locked, ...open] = inputs(html)
    expect(locked).toMatch(/ checked/)
    expect(locked).toMatch(/ disabled/)
    for (const input of open) expect(input).not.toMatch(/ disabled/)
    const noteId = locked!.match(/aria-describedby="([^"]+)"/)?.[1]
    expect(noteId).toBeTruthy()
    expect(html).toContain(`id="${noteId}"`)
    expect(html.match(/app\.columnLocked/g)).toHaveLength(1)
  })

  it('emits toggle with the id and the new visibility', async () => {
    const onToggle = vi.fn()
    const { html, updates } = render({ onToggle })
    await html
    updates.get('Department')!(false)
    updates.get('Email')!(true)
    expect(onToggle.mock.calls).toEqual([['department', false], ['email', true]])
  })

  it('names the trigger and holds it disabled until hydrated', async () => {
    const trigger = async (hydrated: boolean) => (await render({}, hydrated).html).match(/<button[^>]*>/)?.[0] ?? ''
    expect(await trigger(false)).toContain('label="app.columns"')
    expect(await trigger(false)).toMatch(/ disabled/)
    expect(await trigger(true)).not.toMatch(/ disabled/)
  })
})
