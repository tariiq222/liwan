import { readFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import * as Vue from 'vue'
import { h } from 'vue'
import { describe, expect, it } from 'vitest'
import * as shellCount from '../app/utils/shellCount'
import { renderShared } from './helpers/renderShared'

const root = fileURLToPath(new URL('..', import.meta.url))
const navListFile = join(root, 'app/components/shared/layout/SettingsNavList.vue')
const navRowFile = join(root, 'app/components/shared/layout/SettingsNavRow.vue')
const shellNavRowFile = resolve(root, 'app/components/shell/ShellNavRow.vue')

const PHYSICAL_DIRECTION = /(?<![\w-])(?:ml|mr|pl|pr)-(?:\d|px|auto|\[)|(?<![\w-])(?:left|right)-(?:\d|px|full|auto|\[)|(?<![\w-])text-(?:left|right)(?![\w-])/
const RAW_RADIUS = /(?<![\w-])rounded-(?:sm|md|lg|xl|2xl|3xl|\[)/
const FORBIDDEN_IMPORTS = /(?:apps\/web|@liwan\/contracts|from\s+['"](?:@@?|~~?)\/)/

const statusBadgeStub = Vue.defineComponent({
  inheritAttrs: false,
  props: { tone: String, label: String },
  setup(props) {
    return () => h('span', { 'data-slot': 'status-badge', 'data-tone': props.tone }, props.label)
  },
})

const passthrough = (tag: string) => Vue.defineComponent({
  inheritAttrs: false,
  setup(_, { attrs, slots }) {
    return () => h(tag, attrs, slots.default?.())
  },
})

const slotOnly = Vue.defineComponent({
  props: { label: String, always: Boolean, disabled: Boolean },
  setup(_, { slots }) {
    return () => slots.default?.()
  },
})

const rowStubs = { SharedStatusBadge: statusBadgeStub }

describe('SharedSettingsNavList', () => {
  it('stays presentational with no style blocks, physical edges, raw radii, or app imports', () => {
    for (const file of [navListFile, navRowFile, shellNavRowFile]) {
      const source = readFileSync(file, 'utf8')
      expect(source, `${file} must not contain <style>`).not.toMatch(/<style(?:\s|>)/)
      expect(PHYSICAL_DIRECTION.test(source), `${file} must use logical direction classes`).toBe(false)
      expect(RAW_RADIUS.test(source), `${file} must use named radius tokens`).toBe(false)
      expect(FORBIDDEN_IMPORTS.test(source), `${file} must satisfy UI1`).toBe(false)
    }
  })

  it('renders a titled section with Sadu diamond mark, description, actions, anchor class, and card slot', async () => {
    const html = await renderShared(
      'SettingsNavList',
      { id: 'org', title: 'المنشأة', description: 'إعدادات الهوية والفروع.', testId: 'nav-list-org' },
      {
        actions: () => h('button', { type: 'button', 'data-test': 'header-action' }, 'إجراء'),
        default: () => h('div', { 'data-test': 'row-child' }, 'صف'),
      },
    )
    expect(html).toContain('id="org"')
    expect(html).toContain('data-testid="nav-list-org"')
    expect(html).toContain('data-slot="settings-nav-list"')
    expect(html).toContain('liwan-settings-nav-list')
    expect(html).toContain('liwan-settings-anchor')
    expect(html).toContain('aria-labelledby="org-heading"')
    expect(html).toContain('liwan-sadu-diamond-mark')
    expect(html).toContain('المنشأة')
    expect(html).toContain('إعدادات الهوية والفروع.')
    expect(html).toContain('data-test="header-action"')
    expect(html).toContain('data-slot="settings-nav-card"')
    expect(html).toContain('class="liwan-settings-nav-card"')
    expect(html).toContain('data-test="row-child"')
  })

  it('omits the header and anchor class when title, description, actions, and id are absent', async () => {
    const html = await renderShared(
      'SettingsNavList',
      {},
      { default: () => h('div', 'محتوى') },
    )
    expect(html).toContain('data-slot="settings-nav-list"')
    expect(html).not.toContain('liwan-settings-anchor')
    expect(html).not.toContain('<header')
    expect(html).toContain('data-slot="settings-nav-card"')
    expect(html).toContain('محتوى')
  })
})

describe('SharedSettingsNavRow', () => {
  it('renders a NuxtLink with tinted icon, status dot, badge, summary, trailing slot, and RTL-mirrored chevron in link mode', async () => {
    const html = await renderShared(
      'SettingsNavRow',
      {
        label: 'ملف المنشأة',
        summary: 'الاسم الرسمي والعنوان.',
        icon: 'i-lucide-building-2',
        tint: 'indigo',
        to: '/settings/company',
        status: 'ok',
        badge: 'مكتمل',
        badgeTone: 'success',
        testId: 'row-company',
      },
      { trailing: () => h('span', { 'data-test': 'meta' }, 'مُحدّث') },
      { stubs: rowStubs },
    )
    expect(html).toMatch(/^<a\b/)
    expect(html).toContain('to="/settings/company"')
    expect(html).toContain('class="liwan-settings-nav-row"')
    expect(html).toContain('data-testid="row-company"')
    expect(html).toContain('liwan-icon-tile liwan-icon-tile--md')
    expect(html).toContain('data-tint="indigo"')
    expect(html).toContain('name="i-lucide-building-2"')
    expect(html).toContain('ملف المنشأة')
    expect(html).toContain('الاسم الرسمي والعنوان.')
    expect(html).toContain('liwan-settings-status-dot')
    expect(html).toContain('data-status="ok"')
    expect(html).toContain('data-slot="status-badge"')
    expect(html).toContain('data-tone="success"')
    expect(html).toContain('مكتمل')
    expect(html).toContain('data-test="meta"')
    expect(html).toContain('name="i-lucide-chevron-right"')
    expect(html).toContain('rtl:rotate-180')
    expect(html).not.toContain('data-has-control')
  })

  it('defaults icon tint to ink and renders all supported tints and statuses', async () => {
    const defaultTint = await renderShared('SettingsNavRow', { label: 'عام', icon: 'i-lucide-settings', to: '/settings' }, {}, { stubs: rowStubs })
    expect(defaultTint).toContain('data-tint="ink"')
    expect(defaultTint).not.toContain('liwan-settings-status-dot')

    for (const tint of ['ink', 'indigo', 'emerald', 'coral', 'blue', 'teal', 'violet', 'amber', 'sky'] as const) {
      const html = await renderShared('SettingsNavRow', { label: tint, icon: 'i-lucide-circle', tint, to: '/settings' }, {}, { stubs: rowStubs })
      expect(html, tint).toContain(`data-tint="${tint}"`)
    }

    for (const status of ['ok', 'warn', 'off', 'info'] as const) {
      const html = await renderShared('SettingsNavRow', { label: status, status, to: '/settings' }, {}, { stubs: rowStubs })
      expect(html, status).toContain(`data-status="${status}"`)
    }
  })

  it('renders a clickable button with trailing RTL-mirrored chevron and supports disabled state', async () => {
    const enabled = await renderShared(
      'SettingsNavRow',
      { label: 'إعادة المزامنة', icon: 'i-lucide-refresh-cw', tint: 'teal', clickable: true },
      {},
      { stubs: rowStubs },
    )
    expect(enabled).toMatch(/^<button\b/)
    expect(enabled).toContain('type="button"')
    expect(enabled).toContain('name="i-lucide-chevron-right"')
    expect(enabled).toContain('rtl:rotate-180')
    expect(enabled).not.toMatch(/<button[^>]*\sdisabled/)

    const disabled = await renderShared(
      'SettingsNavRow',
      { label: 'إعادة المزامنة', clickable: true, disabled: true, disabledReason: 'جارٍ التحديث حاليًا.' },
      {},
      { stubs: rowStubs },
    )
    expect(disabled).toMatch(/^<button\b[^>]*\sdisabled/)
    expect(disabled).toContain('text-status-warning-foreground')
    expect(disabled).toContain('جارٍ التحديث حاليًا.')
  })

  it('renders a labelled group without a chevron when hosting an inline control in the default slot', async () => {
    const html = await renderShared(
      'SettingsNavRow',
      { label: 'التنبيهات الفورية', icon: 'i-lucide-bell', tint: 'amber', to: '/ignored-when-control', id: 'alerts-row' },
      {
        summary: () => h('span', { 'data-test': 'custom-summary' }, 'ملخص مخصص'),
        default: () => h('input', { type: 'checkbox', 'data-test': 'inline-switch' }),
      },
      { stubs: rowStubs },
    )
    expect(html).toMatch(/^<div\b/)
    expect(html).toContain('role="group"')
    expect(html).toContain('aria-labelledby="alerts-row-label"')
    expect(html).toContain('id="alerts-row-label"')
    expect(html).toContain('data-has-control="true"')
    expect(html).toContain('data-test="custom-summary"')
    expect(html).toContain('data-test="inline-switch"')
    expect(html).not.toContain('i-lucide-chevron-right')
  })

  it('renders a disabled link as a non-navigable group row with its warning reason and no chevron', async () => {
    const html = await renderShared(
      'SettingsNavRow',
      {
        label: 'تصدير البيانات',
        icon: 'i-lucide-download',
        tint: 'coral',
        to: '/settings/export',
        disabled: true,
        disabledReason: 'يتطلب صلاحية المالك.',
      },
      {},
      { stubs: rowStubs },
    )
    expect(html).toMatch(/^<div\b/)
    expect(html).toContain('role="group"')
    expect(html).toContain('data-disabled="true"')
    expect(html).not.toContain('aria-disabled')
    expect(html).not.toContain('i-lucide-chevron-right')
    expect(html).toContain('data-slot="settings-nav-row-reason"')
    expect(html).toContain('text-status-warning-foreground')
    expect(html).toContain('يتطلب صلاحية المالك.')
  })
})

describe('ShellNavRow icon tint', () => {
  const renderShellRow = (item: Record<string, unknown>) => renderShared(
    shellNavRowFile,
    { item: { id: 'item', label: 'الإعدادات', icon: 'i-lucide-settings', to: '/settings', ...item } },
    {},
    {
      stubs: { ShellAppTile: passthrough('span'), ShellTip: slotOnly },
      modules: { '../../utils/shellCount': shellCount },
    },
  )

  it('renders a small tinted icon tile when tint is set without app', async () => {
    const html = await renderShellRow({ tint: 'emerald' })
    expect(html).toContain('liwan-icon-tile liwan-icon-tile--sm')
    expect(html).toContain('data-tint="emerald"')
    expect(html).toContain('class="size-4"')
    expect(html).not.toContain('liwan-shell-icon')
  })

  it('prefers ShellAppTile when app is set, and falls back to plain UIcon when neither app nor tint is set', async () => {
    const withApp = await renderShellRow({ app: 'crm', tint: 'blue' })
    expect(withApp).toContain('app="crm"')
    expect(withApp).not.toContain('liwan-icon-tile')
    expect(withApp).not.toContain('liwan-shell-icon')

    const plain = await renderShellRow({})
    expect(plain).toContain('liwan-shell-icon')
    expect(plain).not.toContain('liwan-icon-tile')
  })
})
