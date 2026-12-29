import { resolve } from 'node:path'
import * as Vue from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import * as formatDate from '@liwan/ui/app/utils/formatDate'
import type { ShellNotice } from '../../../utils/shellNotices'
import ar from '../../../../i18n/locales/ar/demo.json'
import en from '../../../../i18n/locales/en/demo.json'

afterEach(() => vi.unstubAllGlobals())

const demo: ShellNotice = {
  key: 'demo_active', severity: 'info', messageKey: 'demo.notice.active', params: { time: '23:45' },
  action: { labelKey: 'demo.notice.requestCall', to: '/demo/quote' }, dismissible: false,
}
async function mountNotice(notice: ShellNotice = demo, locale: 'ar' | 'en' = 'ar') {
  const messages = Object.fromEntries(Object.entries((locale === 'ar' ? ar : en).demo.notice).map(([key, value]) => [`demo.notice.${key}`, value]))
  const modalOpen = Vue.ref(false)
  const summaryOpen = Vue.ref(false)
  const hydrated = Vue.ref(false)
  const component = loadShared(resolve(import.meta.dirname, '../ShellNoticeBar.vue'), {
    globals: { useActionModalOpen: () => modalOpen, useHydrated: () => hydrated },
    messages, modules: { '@liwan/ui/app/utils/formatDate': formatDate },
  })
  const current = Vue.ref(notice)
  const dismiss = vi.fn()
  const reopen = vi.fn()
  const app = hostRenderer.createApp({ setup: () => () => Vue.h(component, { notice: current.value, summaryOpen: summaryOpen.value, onDismiss: dismiss, onReopen: reopen }) })
  for (const [name, stub] of Object.entries(DEFAULT_STUBS)) app.component(name, stub)
  const host = createHostNode()
  vi.stubGlobal('document', { body: host })
  app.mount(host)
  await Vue.nextTick()
  return { app, current, dismiss, reopen, host, modalOpen, summaryOpen, hydrated, byId: (id: string) => findNode(host, node => node.props['data-testid'] === id) }
}

describe('ShellNoticeBar demo', () => {
  it.each(['ar', 'en'] as const)('renders a compact edge tab outside content and reopens the summary (%s)', async locale => {
    const { app, byId, host, reopen } = await mountNotice(demo, locale)
    const edge = byId('demo-edge-tab')!
    expect(edge).toBeTruthy()
    expect(edge.props.class).toContain('fixed')
    expect(edge.props.class).toContain('end-0')
    ;(edge.props.onClick as () => void)()
    expect(reopen).toHaveBeenCalledOnce()
    expect(byId('demo-notice-time')?.text).toBe('23:45')
    expect(byId('demo-notice-time')?.props.dir).toBe('ltr')
    expect(byId('demo-notice-safety')).toBeUndefined()
    expect(findNode(host, node => Boolean(node.props['aria-live']))).toBeUndefined()
    app.unmount()
  })

  it('keeps the teleported tab clear of forms while a modal is open and updates the clock quietly', async () => {
    const { app, host, current, byId, modalOpen, hydrated } = await mountNotice()
    expect(byId('demo-edge-tab')?.props.disabled).toBe(true)
    expect(byId('demo-edge-tab')?.parent).toBe(host)
    hydrated.value = true
    current.value = { ...demo, params: { time: '22:19' } }
    await Vue.nextTick()
    expect(byId('demo-edge-tab')?.props.disabled).toBe(false)
    expect(byId('demo-notice-time')?.text).toBe('22:19')
    modalOpen.value = true
    await Vue.nextTick()
    expect(byId('demo-edge-tab')).toBeUndefined()
    modalOpen.value = false
    await Vue.nextTick()
    expect(byId('demo-notice-time')?.text).toBe('22:19')
    app.unmount()
  })

  it('hides the tab for the state-backed welcome and restores it after closing', async () => {
    const { app, byId, summaryOpen, modalOpen } = await mountNotice()
    expect(modalOpen.value).toBe(false)
    expect(byId('demo-edge-tab')).toBeDefined()
    summaryOpen.value = true
    await Vue.nextTick()
    expect(byId('demo-edge-tab')).toBeUndefined()
    summaryOpen.value = false
    await Vue.nextTick()
    expect(byId('demo-edge-tab')).toBeDefined()
    app.unmount()
  })

  it('preserves warning and read-only context without a call action on the tab', async () => {
    const { app, byId } = await mountNotice({ ...demo, severity: 'warning', messageKey: 'demo.notice.activeReadOnly' })
    expect(byId('demo-notice-ending')).toBeTruthy()
    expect(byId('demo-notice-read-only')).toBeTruthy()
    expect(byId('demo-notice-action')).toBeUndefined()
    app.unmount()
  })

  it('keeps the ordinary alert action and dismissal behavior for subscription notices', async () => {
    const { app, byId, dismiss } = await mountNotice({ key: 'trial_ending', severity: 'info', messageKey: 'subscription.notice.trialEnding', params: { days: 6 }, dismissible: { hours: 24 }, action: { labelKey: 'subscription.notice.actions.choosePlan', to: '/subscription/change' } })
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
