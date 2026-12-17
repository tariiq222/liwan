import { describe, expect, it } from 'vitest'
import { renderShared } from '../../../../../test/helpers/renderShared'

const options = [
  { value: 'none', label: 'بلا اعتماد', description: 'تُغلق المشاريع مباشرة.' },
  { value: 'project_manager', label: 'اعتماد مدير المشروع', description: 'يعتمد المدير قبل الإغلاق.' },
  { value: 'board', label: 'اعتماد اللجنة', description: 'غير متاح.', disabled: true, disabledReason: 'يتطلب تفعيل الحوكمة أولًا.' },
]

describe('SharedOptionCards', () => {
  it('is a native radio group named by its label, one card per option with its title and description', async () => {
    const html = await renderShared('OptionCards', { modelValue: 'none', options, label: 'اعتماد الإغلاق' }, {}, { hydrated: true })
    expect(html).toContain('role="radiogroup"')
    expect(html).toContain('aria-label="اعتماد الإغلاق"')
    expect(html.match(/type="radio"/g)).toHaveLength(3)
    for (const option of options) expect(html).toContain(option.label)
    expect(html).toContain('تُغلق المشاريع مباشرة.')
    expect(html).toContain('text-sm leading-6 text-toned')
  })

  it('marks only the chosen card selected and checks only its radio', async () => {
    const html = await renderShared('OptionCards', { modelValue: 'project_manager', options, label: 'x' }, {}, { hydrated: true })
    expect(html.match(/data-selected="true"/g)).toHaveLength(1)
    expect(html.match(/checked/g)).toHaveLength(1)
  })

  it('disables a card with its own reason, and every card before hydration', async () => {
    const html = await renderShared('OptionCards', { modelValue: 'none', options, label: 'x' }, {}, { hydrated: true })
    expect(html).toContain('يتطلب تفعيل الحوكمة أولًا.')
    expect(html.match(/disabled/g)?.length).toBeGreaterThanOrEqual(1)
    const before = await renderShared('OptionCards', { modelValue: 'none', options, label: 'x' }, {}, { hydrated: false })
    expect(before.match(/data-disabled="true"/g)).toHaveLength(3)
  })

  it('renders a lock icon beside the label only when option.locked is true', async () => {
    const withLock = [
      { value: 'standard', label: 'قياسي', description: 'مفعل بشكل دائم.', disabled: true, locked: true },
      { value: 'custom', label: 'مخصص', description: 'خيار بديل.' },
    ]
    const html = await renderShared('OptionCards', { modelValue: 'standard', options: withLock, label: 'x' }, {}, { hydrated: true })
    expect(html.match(/data-slot="option-lock"/g)).toHaveLength(1)
    expect(html).toContain('name="i-lucide-lock"')
    expect(html).toContain('aria-hidden="true"')
  })

  it('marks the group aria-disabled while busy but leaves the radios enabled so focus is kept', async () => {
    const busy = await renderShared('OptionCards', { modelValue: 'none', options, label: 'x', busy: true }, {}, { hydrated: true })
    expect(busy).toContain('role="radiogroup"')
    expect(busy).toContain('aria-disabled="true"')
    expect(busy.match(/ disabled(?=[\s>])/g)).toHaveLength(1)
    const idle = await renderShared('OptionCards', { modelValue: 'none', options, label: 'x' }, {}, { hydrated: true })
    expect(idle).not.toContain('aria-disabled')
  })
})
