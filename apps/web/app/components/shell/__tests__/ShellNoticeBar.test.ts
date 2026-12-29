import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer, type HostNode } from '@liwan/ui/test/helpers/hostRenderer'
import * as formatDate from '@liwan/ui/app/utils/formatDate'
import type { ShellNotice } from '../../../utils/shellNotices'
import ar from '../../../../i18n/locales/ar/demo.json'
import en from '../../../../i18n/locales/en/demo.json'

const demo: ShellNotice = {
  key: 'demo_active', severity: 'info', messageKey: 'demo.notice.active', params: { time: '23:45' },
  action: { labelKey: 'demo.notice.requestQuote', to: '/demo/quote' }, dismissible: false,
}
function mountNotice(notice: ShellNotice = demo, locale: 'ar' | 'en' = 'ar') {
  const messages = Object.fromEntries(Object.entries((locale === 'ar' ? ar : en).demo.notice).map(([key, value]) => [`demo.notice.${key}`, value]))
  const component = loadShared(resolve(import.meta.dirname, '../ShellNoticeBar.vue'), {
    messages, modules: { '@liwan/ui/app/utils/formatDate': formatDate },
  })
  const current = Vue.ref(notice)
  const dismiss = vi.fn()
  const app = hostRenderer.createApp({ setup: () => () => Vue.h(component, { notice: current.value, onDismiss: dismiss }) })
  for (const [name, stub] of Object.entries(DEFAULT_STUBS)) app.component(name, stub)
  const host = createHostNode()
  app.mount(host)
  return { app, current, dismiss, host, byId: (id: string) => findNode(host, node => node.props['data-testid'] === id) }
}

// Mixed icon/text content is stored in child nodes, like DOM textContent.
function visibleText(node: HostNode | undefined): string {
  if (!node || node.type === 'comment' || node.props['aria-hidden'] === 'true') return ''
  return (node.text ?? node.children.map(visibleText).join('')).trim()
}

describe('ShellNoticeBar demo', () => {
  it.each(['ar', 'en'] as const)('separates the demo heading, safety message, labeled LTR countdown and primary action (%s)', locale => {
    const { app, host, byId } = mountNotice(demo, locale)
    const words = (locale === 'ar' ? ar : en).demo.notice
    expect(byId('demo-notice-title')?.text).toBe(words.title)
    expect(byId('demo-notice-safety')?.text).toBe(words.active)
    expect(byId('demo-notice-time-label')?.text).toBe(words.timeRemaining)
    expect(byId('demo-notice-time')?.text).toBe('23:45')
    expect(byId('demo-notice-time')?.props.dir).toBe('ltr')
    expect(byId('demo-notice-action')?.props.href).toBe('/demo/quote')
    expect(byId('demo-notice-action')?.props.color).toBe('primary')
    expect(visibleText(byId('demo-notice-action'))).toBe(words.requestQuote)
    expect(findNode(host, node => node.props.role === 'status' || node.props.role === 'alert')).toBeUndefined()
    expect(byId('demo-notice-read-only')).toBeUndefined()
    expect(byId('demo-notice-ending')).toBeUndefined()
    app.unmount()
  })

  it.each(['ar', 'en'] as const)('updates the countdown without a live region and preserves urgent and read-only warnings (%s)', async locale => {
    const { app, current, host, byId } = mountNotice({ ...demo, severity: 'warning', messageKey: 'demo.notice.activeReadOnly' }, locale)
    const words = (locale === 'ar' ? ar : en).demo.notice
    expect(visibleText(byId('demo-notice-safety'))).toBe(words.active)
    expect(visibleText(byId('demo-notice-read-only'))).toBe(words.activeReadOnly)
    expect(visibleText(byId('demo-notice-ending'))).toBe(words.endingSoon)
    current.value = { ...current.value, params: { time: '01:19' } }
    await Vue.nextTick()
    expect(byId('demo-notice-time')?.text).toBe('01:19')
    expect(visibleText(byId('demo-notice-safety'))).toBe(words.active)
    expect(visibleText(byId('demo-notice-read-only'))).toBe(words.activeReadOnly)
    expect(visibleText(byId('demo-notice-ending'))).toBe(words.endingSoon)
    expect(findNode(host, node => node.props['aria-live'] === 'polite' || node.props['aria-live'] === 'assertive')).toBeUndefined()
    app.unmount()
  })

  it('does not invent an action for a demo viewed by vendor support', () => {
    const { action: _action, ...supportDemo } = demo
    const { app, byId } = mountNotice(supportDemo)
    expect(byId('demo-notice-title')).toBeTruthy()
    expect(byId('demo-notice-action')).toBeUndefined()
    app.unmount()
  })

  it('keeps the ordinary alert action and dismissal behavior for subscription notices', () => {
    const { app, byId, dismiss } = mountNotice({ key: 'trial_ending', severity: 'info', messageKey: 'subscription.notice.trialEnding', params: { days: 6 }, dismissible: { hours: 24 }, action: { labelKey: 'subscription.notice.actions.choosePlan', to: '/subscription/change' } })
    const notice = byId('shell-notice')!
    expect(notice.props.role).toBe('status')
    expect(notice.props.close).toBe(true)
    expect(notice.props.actions).toEqual([{ label: 'subscription.notice.actions.choosePlan', to: '/subscription/change', color: 'info', variant: 'solid' }])
    ;(notice.props['onUpdate:open'] as () => void)()
    expect(dismiss).toHaveBeenCalledOnce()
    expect(byId('demo-notice-title')).toBeUndefined()
    app.unmount()
  })
})
