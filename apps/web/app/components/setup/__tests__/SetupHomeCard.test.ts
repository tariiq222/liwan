import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { SETUP_STEP_KEYS, SetupProgressSchema } from '@liwan/contracts'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'

const file = resolve(import.meta.dirname, '../SetupHomeCard.vue')
const UButton = Vue.defineComponent({ inheritAttrs: false, props: { to: { type: String, default: '' }, label: { type: String, default: '' } }, setup: (props, { attrs }) => () => Vue.h('a', { ...attrs, href: props.to }, props.label) })
const SharedProgress = Vue.defineComponent({ props: { value: { type: Number, default: 0 } }, setup: props => () => Vue.h('i', { 'data-value': props.value }) })
const messages = {
  'setup.home.title': 'أكمل إعداد شركتك',
  'setup.home.description': 'تبقّت خطوات قليلة لتجهيز ليوان لفريقك.',
  'setup.home.open': 'تابع الإعداد',
  'setup.home.completeTitle': 'اكتملت خطوات الإعداد',
  'setup.home.completeDescription': 'راجِع خطواتك ثم أنهِ الإعداد لإخفاء هذه البطاقة.',
  'setup.home.finish': 'إنهاء الإعداد',
  'setup.progress': '{done} من {total} خطوات',
  'setup.progressLabel': 'تقدّم',
}
const progress = (done: number, closed_at: string | null = null) => SetupProgressSchema.parse({
  steps: SETUP_STEP_KEYS.map((key, index) => ({ key, outcome: index < done ? 'done' : null, recorded_by: null, recorded_at: null })),
  closed_at,
  complete: done >= SETUP_STEP_KEYS.length,
})

async function render({ allowed = true, data = progress(2) as ReturnType<typeof progress> | null, me = { capabilities: [] } as Record<string, unknown> } = {}) {
  const useSetupProgress = vi.fn((_enabled: () => boolean) => ({ data: Vue.ref(data ?? undefined) }))
  const html = await renderShared(file, {}, {}, {
    messages, stubs: { ...DEFAULT_STUBS, UButton, SharedProgress },
    globals: { useMe: () => ({ me: Vue.ref(me) }) },
    modules: {
      '@/composables/setup/useSetupProgress': { useSetupProgress },
      '@/composables/setup/setupSteps': { ...(await import('../../../composables/setup/setupSteps')), canUseSetup: () => allowed },
    },
  })
  return { html, useSetupProgress }
}

describe('SetupHomeCard', () => {
  it('shows "n of 6 steps" and a link to /setup while the wizard is open', async () => {
    const { html } = await render()
    expect(html).toContain('2 من 6 خطوات')
    expect(html).toContain('أكمل إعداد شركتك')
    expect(html).toContain('تابع الإعداد')
    expect(html).toMatch(/href="\/setup"/)
    expect(html).toContain('data-value="33.33333333333333"')
  })

  it('shows completion messaging instead of "steps left" when all 6 steps are handled but not yet closed', async () => {
    const { html } = await render({ data: progress(6, null) })
    expect(html).toContain('اكتملت خطوات الإعداد')
    expect(html).toContain('إنهاء الإعداد')
    expect(html).not.toContain('تبقّت خطوات قليلة')
    expect(html).toContain('6 من 6 خطوات')
    expect(html).toContain('data-value="100"')
  })

  it('asks for the progress only when the route admits the user', async () => {
    const denied = await render({ allowed: false, data: null })
    expect(denied.useSetupProgress.mock.calls[0]![0]()).toBe(false)
    expect(denied.html).not.toContain('setup-home-card')
    const allowed = await render()
    expect(allowed.useSetupProgress.mock.calls[0]![0]()).toBe(true)
  })

  it('shows nothing once the wizard is closed or when the progress could not be read', async () => {
    expect((await render({ data: progress(6, '2026-11-13T10:00:00') })).html).not.toContain('setup-home-card')
    expect((await render({ data: null })).html).not.toContain('setup-home-card')
  })

  it('shrinks the total to visible in-plan steps and marks complete when all visible steps are done', async () => {
    const noInboxOrCustomers = {
      is_root_company: true,
      capabilities: ['settings.company.manage', 'settings.company.read', 'access.users.read'],
      platform: { readable_features: ['crm.enabled'], writable_features: ['crm.enabled'], state: 'active', read_only: false },
    }
    const { html } = await render({ data: progress(4, null), me: noInboxOrCustomers })
    expect(html).toContain('4 من 4 خطوات')
    expect(html).toContain('اكتملت خطوات الإعداد')
    expect(html).toContain('data-value="100"')
  })
})
