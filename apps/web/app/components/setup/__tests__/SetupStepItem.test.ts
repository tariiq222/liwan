import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import type { SetupOutcome } from '@liwan/contracts'
import type { SetupTargetAccess } from '../../../composables/setup/setupSteps'

const file = resolve(import.meta.dirname, '../SetupStepItem.vue')
const UButton = Vue.defineComponent({
  inheritAttrs: false,
  props: { to: { type: String, default: '' }, label: { type: String, default: '' }, loading: { type: Boolean, default: false }, disabled: { type: Boolean, default: false } },
  setup: (props, { attrs }) => () => Vue.h(props.to ? 'a' : 'button', {
    ...attrs,
    href: props.to || undefined,
    'data-loading': props.loading ? 'true' : undefined,
    disabled: props.to ? undefined : props.disabled || undefined,
  }, props.label),
})
const SharedStatusBadge = Vue.defineComponent({
  props: { label: { type: String, default: '' }, tone: { type: String, default: '' } },
  setup: props => () => Vue.h('b', { 'data-tone': props.tone }, props.label),
})
const messages = {
  'setup.steps.team.title': 'الفريق', 'setup.steps.team.purpose': 'أضف زملاءك', 'setup.steps.team.action': 'افتح المستخدمين',
  'setup.state.todo': 'للإنجاز', 'setup.state.done': 'منجزة', 'setup.state.skipped': 'متخطّاة',
  'setup.actions.done': 'تمت', 'setup.actions.skip': 'تخطَّ', 'setup.actions.reopen': 'أعدها للإنجاز',
  'setup.notes.feature': 'خارج الخطة: غير مضمَّن في باقتك', 'setup.notes.permission': 'لا صلاحية', 'setup.notes.permissionHolder': 'يكملها {holder}', 'setup.steps.team.holder': 'مدير الفريق',
}

const render = (props: {
  outcome: SetupOutcome | null
  access: SetupTargetAccess
  index?: number
  busy?: boolean
  loadingAction?: SetupOutcome | 'reopen' | null
  disabled?: boolean
}) => renderShared(file, { stepKey: 'team', index: 3, busy: false, ...props }, {}, {
  messages, stubs: { ...DEFAULT_STUBS, UButton, SharedStatusBadge },
  globals: { useHydrated: () => Vue.ref(true) },
})

describe('SetupStepItem', () => {
  it('tells vendor support why a purchase step has no link, not who else holds the permission', async () => {
    const html = await render({ outcome: null, access: { kind: 'support' } })
    expect(html).toMatch(/data-testid="setup-step-note"[^>]*>subscription\.support\.title</)
    expect(html).not.toContain('setup-step-open'); expect(html).not.toContain('أضف زملاءك')
  })

  it('shows the step number, purpose, state, link to the owning page, and done/skip while open', async () => {
    const html = await render({ outcome: null, access: { kind: 'open', to: '/settings/team/users' } })
    expect(html).toContain('data-testid="setup-step-indicator"')
    expect(html).toContain('>3<')
    expect(html).toContain('أضف زملاءك')
    expect(html).toContain('للإنجاز')
    expect(html).toMatch(/href="\/settings\/team\/users"/)
    for (const id of ['setup-step-done', 'setup-step-skip']) expect(html).toContain(id)
    expect(html).not.toContain('setup-step-reopen')
  })

  it('uses neutral tone (never warning) for skipped steps and offers reopen once handled', async () => {
    const html = await render({ outcome: 'skipped', access: { kind: 'open', to: '/x' } })
    expect(html).toContain('متخطّاة')
    expect(html).toContain('data-tone="neutral"')
    expect(html).not.toContain('data-tone="warning"')
    expect(html).toContain('setup-step-reopen')
    expect(html).not.toContain('setup-step-done')
  })

  it('shows a neutral note instead of warning text or a dead link when the application is outside the plan', async () => {
    const feature = await render({ outcome: null, access: { kind: 'feature' } })
    expect(feature).toContain('خارج الخطة')
    expect(feature).not.toContain('text-warning')
    expect(feature).not.toContain('setup-step-open')
    expect(feature).toContain('setup-step-skip')
  })

  it('names who can complete a step the viewer lacks the permission for, and keeps it skippable', async () => {
    const html = await render({ outcome: null, access: { kind: 'permission' } })
    expect(html).toContain('يكملها مدير الفريق')
    expect(html).not.toContain('text-warning')
    expect(html).not.toContain('setup-step-open')
    expect(html).toContain('setup-step-skip')
  })

  it('shows loading only on the clicked action while disabling concurrent mutations', async () => {
    const html = await render({ outcome: null, access: { kind: 'open', to: '/x' }, busy: true, loadingAction: 'done' })
    expect(html).toMatch(/data-loading="true"[^>]*data-testid="setup-step-done"|data-testid="setup-step-done"[^>]*data-loading="true"/)
    expect(html).not.toMatch(/data-loading="true"[^>]*data-testid="setup-step-skip"|data-testid="setup-step-skip"[^>]*data-loading="true"/)
  })

  it('hides step mutation buttons and skip notes while the wizard is closed (disabled) while keeping the direct page link', async () => {
    const openStep = await render({ outcome: 'done', access: { kind: 'open', to: '/settings/team/users' }, disabled: true })
    expect(openStep).toMatch(/href="\/settings\/team\/users"/)
    expect(openStep).not.toContain('setup-step-done')
    expect(openStep).not.toContain('setup-step-skip')
    expect(openStep).not.toContain('setup-step-reopen')

    const gatedOpenStep = await render({ outcome: null, access: { kind: 'feature' }, disabled: true })
    expect(gatedOpenStep).not.toContain('setup-step-note')
    expect(gatedOpenStep).not.toContain('setup-step-skip')
  })
})
