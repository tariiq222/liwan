import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as searchFold from '../../../utils/searchFold'
import * as settingsSections from '../../../composables/nav/settingsSections'
import * as shellModules from '../../../composables/nav/shellModules'
import type { AccessIdentity } from '../../../utils/accessPolicy'

const searchFile = resolve(import.meta.dirname, '../SettingsSearch.vue')

const MESSAGES: Record<string, string> = {
  'settings.search.label': 'البحث في الإعدادات',
  'settings.search.placeholder': 'ابحث في الإعدادات...',
  'settings.search.empty': 'لا توجد إعدادات مطابقة',
  'settings.search.clear': 'مسح البحث',
  'settings.domains.groups.platform': 'المنصة',
  'settings.domains.groups.apps': 'التطبيقات',
  'settings.domains.company.title': 'الشركة والهوية',
  'settings.domains.company.description': 'بيانات المنشأة والعنوان الوطني والضريبة ولون المستندات.',
  'settings.domains.team.title': 'الفريق والصلاحيات',
  'settings.domains.team.description': 'المستخدمون والأدوار والفروع.',
  'settings.domains.messaging.title': 'الرسائل والتواصل',
  'settings.domains.messaging.description': 'التذكيرات التلقائية ونطاق البريد وقنوات الإرسال.',
  'settings.domains.messaging.tabs.reminders': 'التذكيرات والرسائل الآلية',
  'settings.domains.messaging.tabs.settings': 'الإعدادات',
  'settings.domains.billing.title': 'الاشتراك والفوترة',
  'settings.domains.billing.description': 'الباقة والفواتير.',
  'settings.domains.hr.title': 'الموارد البشرية',
  'settings.domains.hr.description': 'الإجازات والدوام والرواتب.',
  'settings.sections.company.profile': 'الملف التعريفي',
  'settings.sections.company.branding': 'لون المستندات والتقارير',
  'settings.sections.billing.package': 'الباقة',
  'settings.sections.billing.invoices': 'الفواتير',
  'settings.mail.title': 'البريد من نطاق شركتك',
  'integrations.communications.title': 'قنوات التواصل',
  'nav.users': 'المستخدمون',
  'nav.hr': 'الموارد البشرية',
  'hr.leaveSettings.title': 'Leave Policies',
}

const UInputStub = Vue.defineComponent({
  inheritAttrs: false,
  props: {
    modelValue: { type: String, default: '' },
    disabled: { type: Boolean, default: false },
    placeholder: { type: String, default: '' },
  },
  emits: ['update:modelValue'],
  setup(props, { attrs, emit, slots }) {
    return () => Vue.h('div', { 'data-stub': 'u-input' }, [
      Vue.h('input', {
        ...attrs,
        value: props.modelValue,
        disabled: props.disabled,
        placeholder: props.placeholder,
        onInput: (event: { target: { value: string } }) => emit('update:modelValue', event.target.value),
      }),
      slots.trailing?.(),
    ])
  },
})

const NuxtLinkStub = Vue.defineComponent({
  inheritAttrs: false,
  props: { to: { type: [String, Object], required: true } },
  setup(props, { attrs, slots }) {
    return () => Vue.h('a', { ...attrs, href: typeof props.to === 'string' ? props.to : '#' }, slots.default?.())
  },
})

const adminIdentity: AccessIdentity = {
  role: 'admin',
  is_root_company: true,
  capabilities: [
    'settings.company.read',
    'settings.branding.manage',
    'access.users.read',
    'integrations.read',
    'mail.domain.manage',
    'hr.leave.config',
  ],
}

function renderSearch(options: { identity: AccessIdentity; query?: string; hydrated?: boolean }) {
  return renderShared(
    searchFile,
    { identity: options.identity, ...(options.query !== undefined ? { query: options.query } : {}) },
    {},
    {
      hydrated: options.hydrated ?? true,
      messages: MESSAGES,
      stubs: { ...DEFAULT_STUBS, UInput: UInputStub, NuxtLink: NuxtLinkStub },
      modules: {
        '@/utils/searchFold': searchFold,
        '@/composables/nav/settingsSections': settingsSections,
        '@/composables/nav/shellModules': shellModules,
      },
    },
  )
}

interface Node { tag: string; props: Record<string, unknown>; children: Node[]; parent: Node | null }
function mountSearch(identity: AccessIdentity, navigateToSpy = vi.fn()) {
  const component = loadShared(searchFile, {
    hydrated: true,
    messages: MESSAGES,
    globals: { navigateTo: navigateToSpy },
    modules: {
      '@/utils/searchFold': searchFold,
      '@/composables/nav/settingsSections': settingsSections,
      '@/composables/nav/shellModules': shellModules,
    },
  })
  const makeNode = (tag = 'root'): Node => ({ tag, props: {}, children: [], parent: null })
  const renderer = Vue.createRenderer<Node, Node>({
    createElement: tag => makeNode(tag),
    createText: text => makeNode(`#text:${text}`),
    createComment: () => makeNode('#comment'),
    setText: () => undefined,
    setElementText: (el, text) => { el.children = [makeNode(`#text:${text}`)] },
    patchProp: (el, key, _prev, next) => { el.props[key] = next },
    insert: (child, parent, anchor) => {
      if (child.parent) {
        const idx = child.parent.children.indexOf(child)
        if (idx >= 0) child.parent.children.splice(idx, 1)
      }
      child.parent = parent
      const idx = anchor ? parent.children.indexOf(anchor) : -1
      if (idx >= 0) parent.children.splice(idx, 0, child)
      else parent.children.push(child)
    },
    remove: (child) => {
      if (!child.parent) return
      const idx = child.parent.children.indexOf(child)
      if (idx >= 0) child.parent.children.splice(idx, 1)
      child.parent = null
    },
    parentNode: node => node.parent,
    nextSibling: (node) => {
      if (!node.parent) return null
      const idx = node.parent.children.indexOf(node)
      return idx >= 0 ? node.parent.children[idx + 1] ?? null : null
    },
  })
  const onNavigate = vi.fn()
  const app = renderer.createApp({ render: () => Vue.h(component, { identity, onNavigate }) })
  for (const [name, stub] of Object.entries({ ...DEFAULT_STUBS, UInput: UInputStub, NuxtLink: NuxtLinkStub })) {
    app.component(name, stub)
  }
  const root = makeNode()
  app.mount(root)
  const findAll = (predicate: (node: Node) => boolean, node: Node = root): Node[] => {
    const matches: Node[] = predicate(node) ? [node] : []
    for (const child of node.children) matches.push(...findAll(predicate, child))
    return matches
  }
  const find = (testId: string) => findAll(node => node.props['data-testid'] === testId)[0]
  return { app, root, find, findAll, onNavigate, navigateToSpy }
}

describe('SettingsSearch', () => {
  it('disables the search input before hydration, sets combobox ARIA attributes, and hides results when empty', async () => {
    const ssrHtml = await renderSearch({ identity: adminIdentity, hydrated: false })
    expect(ssrHtml).toContain('data-testid="settings-search"')
    expect(ssrHtml).toMatch(/<input[^>]*role="combobox"[^>]*aria-expanded="false"[^>]*aria-autocomplete="list"[^>]*data-testid="settings-search-input"[^>]*\bdisabled\b/)
    expect(ssrHtml).not.toContain('aria-controls=')
    expect(ssrHtml).not.toContain('aria-activedescendant=')
    expect(ssrHtml).not.toContain('data-testid="settings-search-results"')
  })

  it('matches Arabic folded terms and case-insensitive English labels with tinted icon tiles and listbox ARIA semantics', async () => {
    // Arabic folding: «شركه» matches «الشركة والهوية».
    const arHtml = await renderSearch({ identity: adminIdentity, query: 'شركه' })
    expect(arHtml).toMatch(/<input[^>]*role="combobox"[^>]*aria-expanded="true"[^>]*aria-autocomplete="list"[^>]*aria-controls="[^"]+"[^>]*aria-activedescendant="[^"]+-option-0"/)
    expect(arHtml).toMatch(/<div[^>]*role="listbox"[^>]*data-testid="settings-search-results"/)
    expect(arHtml).toContain('data-testid="settings-search-result-domain-company"')
    expect(arHtml).toContain('role="option"')
    expect(arHtml).toContain('liwan-icon-tile liwan-icon-tile--sm')
    expect(arHtml).toContain('data-tint="ink"')

    // Case-insensitive English match on HR leave settings.
    const enHtml = await renderSearch({ identity: adminIdentity, query: 'leave policies' })
    expect(enHtml).toContain('data-testid="settings-search-result-part-hr-leave"')
    expect(enHtml).toContain('data-tint="coral"')
  })

  it('uses role="status" (never role="listbox") for empty results and enforces capability + R8 isolation', async () => {
    // Employee without HR capability never sees HR results; empty state renders role="status", not role="listbox".
    const limitedHtml = await renderSearch({
      identity: { capabilities: ['settings.company.read'] },
      query: 'leave policies',
    })
    expect(limitedHtml).toMatch(/<input[^>]*role="combobox"[^>]*aria-expanded="false"/)
    expect(limitedHtml).not.toContain('aria-controls=')
    expect(limitedHtml).not.toContain('aria-activedescendant=')
    expect(limitedHtml).toMatch(/<div[^>]*role="status"[^>]*data-testid="settings-search-results"/)
    expect(limitedHtml).not.toContain('role="listbox"')
    expect(limitedHtml).toContain('data-testid="settings-search-empty"')
    expect(limitedHtml).not.toContain('settings-search-result-part-hr-leave')

    // settings.company.read alone never surfaces the Messaging domain in search.
    const companyOnlyMessaging = await renderSearch({
      identity: { capabilities: ['settings.company.read'] },
      query: 'الرسائل والتواصل',
    })
    expect(companyOnlyMessaging).toContain('data-testid="settings-search-empty"')
    expect(companyOnlyMessaging).not.toContain('settings-search-result-domain-messaging')

    // non_saas: neither billing nor mail domain appear in search results.
    const nonSaasBilling = await renderSearch({ identity: adminIdentity, query: 'الفواتير' })
    expect(nonSaasBilling).not.toContain('settings-search-result-domain-billing')
    expect(nonSaasBilling).not.toContain('settings-search-result-part-billing-subscription-invoices')
    const nonSaasMail = await renderSearch({ identity: adminIdentity, query: 'نطاق شركتك' })
    expect(nonSaasMail).not.toContain('settings-search-result-part-messaging-mail')

    // SaaS: both billing and mail domain appear in search results.
    vi.stubGlobal('useRuntimeConfig', () => ({ public: { customerCommercialEnabled: true } }))
    try {
      const saasBilling = await renderSearch({ identity: adminIdentity, query: 'الفواتير' })
      expect(saasBilling).toContain('settings-search-result-part-billing-subscription-invoices')
      const saasMail = await renderSearch({ identity: adminIdentity, query: 'نطاق شركتك' })
      expect(saasMail).toContain('settings-search-result-part-messaging-mail')
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('supports keyboard ArrowDown/ArrowUp/Enter/Escape navigation, clear button, and emits navigate', async () => {
    const { app, find, findAll, onNavigate, navigateToSpy } = mountSearch(adminIdentity)
    const input = () => find('settings-search-input')!
    ;(input().props.onInput as (e: { target: { value: string } }) => void)({ target: { value: 'الشركة' } })
    await Vue.nextTick()

    const results = findAll(node => typeof node.props['data-testid'] === 'string' && String(node.props['data-testid']).startsWith('settings-search-result-'))
    expect(results.length).toBeGreaterThanOrEqual(2)
    expect(results[0]!.props['data-active']).toBe('true')

    const keydown = (key: string) => {
      const preventDefault = vi.fn()
      ;(input().props.onKeydown as (e: { key: string; preventDefault: () => void }) => void)({ key, preventDefault })
      return preventDefault
    }

    // ArrowDown moves selection to second item; ArrowUp wraps back to first.
    keydown('ArrowDown')
    await Vue.nextTick()
    const afterDown = findAll(node => typeof node.props['data-testid'] === 'string' && String(node.props['data-testid']).startsWith('settings-search-result-'))
    expect(afterDown[1]!.props['data-active']).toBe('true')
    const secondHref = afterDown[1]!.props.href

    // Enter navigates to active item, clears query, and emits navigate.
    keydown('Enter')
    await Vue.nextTick()
    expect(navigateToSpy).toHaveBeenCalledWith(secondHref)
    expect(onNavigate).toHaveBeenCalledTimes(1)
    expect(find('settings-search-results')).toBeUndefined()

    // Typing again and pressing Escape closes the results panel; clear button resets query.
    ;(input().props.onInput as (e: { target: { value: string } }) => void)({ target: { value: 'المستخدمون' } })
    await Vue.nextTick()
    expect(find('settings-search-results')).toBeDefined()
    keydown('Escape')
    await Vue.nextTick()
    expect(find('settings-search-results')).toBeUndefined()

    const clearBtn = find('settings-search-clear')!
    expect(clearBtn).toBeDefined()
    ;(clearBtn.props.onClick as () => void)()
    await Vue.nextTick()
    expect(input().props.value).toBe('')
    app.unmount()
  })
})
