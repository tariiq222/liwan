import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { shellDocumentTitle } from '../documentTitle'

const messages: Record<string, string> = {
  'app.productName': 'ليوان',
  'app.search': 'بحث',
  'nav.home': 'يومي',
  'nav.allApps': 'كل التطبيقات',
  'nav.account': 'الخدمة الذاتية',
  'nav.projects': 'المشاريع',
  'nav.tasks': 'مهام المشاريع',
  'nav.myTasks': 'أعمالي',
  'nav.settings': 'الإعدادات',
  'notifications.title': 'الإشعارات',
  'settings.domains.messaging.title': 'الرسائل والتواصل',
  'settings.domains.integrations.title': 'التكاملات والدفع',
}
const t = (key: string) => messages[key] ?? key

describe('shellDocumentTitle', () => {
  it('combines the page header title with the product name', () => {
    expect(shellDocumentTitle({ path: '/projects/7', pageTitle: 'مشروع التطوير', t })).toBe('مشروع التطوير · ليوان')
  })

  it('prefers company branding name over the generic product name when set', () => {
    expect(shellDocumentTitle({ path: '/projects', pageTitle: 'المشاريع', brandingName: 'شركة المدار', t })).toBe('المشاريع · شركة المدار')
  })

  it('avoids duplicating the title when page title and product/brand name match', () => {
    expect(shellDocumentTitle({ path: '/', pageTitle: 'ليوان', t })).toBe('ليوان')
    expect(shellDocumentTitle({ path: '/', pageTitle: 'LiwanOS', brandingName: 'liwanos', t })).toBe('liwanos')
  })

  it('falls back to static route labels and module/nav labels when no page header title is registered yet', () => {
    expect(shellDocumentTitle({ path: '/', pageTitle: null, t })).toBe('يومي · ليوان')
    expect(shellDocumentTitle({ path: '/search', pageTitle: null, t })).toBe('بحث · ليوان')
    expect(shellDocumentTitle({ path: '/notifications', pageTitle: null, t })).toBe('الإشعارات · ليوان')
    expect(shellDocumentTitle({ path: '/account/settings', pageTitle: null, t })).toBe('الخدمة الذاتية · ليوان')
    expect(shellDocumentTitle({ path: '/projects', pageTitle: null, activeModule: 'projects', rail: [{ id: 'projects', labelKey: 'nav.projects', to: '/projects' }], t })).toBe('المشاريع · ليوان')
  })

  it('honors withinPaths and excludeWithin when resolving SSR fallback titles for settings sub-routes', () => {
    expect(shellDocumentTitle({ path: '/settings/integrations/communications/senders/new', pageTitle: null, t })).toBe('الرسائل والتواصل · ليوان')
    expect(shellDocumentTitle({ path: '/settings/integrations/connections/1', pageTitle: null, t })).toBe('التكاملات والدفع · ليوان')
    expect(shellDocumentTitle({ path: '/settings/apps/payments/providers/new', pageTitle: null, t })).toBe('التكاملات والدفع · ليوان')
  })

  it('falls back to product name alone when no title or module matches', () => {
    expect(shellDocumentTitle({ path: '/unknown-route-xyz', pageTitle: null, t })).toBe('ليوان')
  })
})

describe('default layout document title integration', () => {
  const layoutFile = resolve(import.meta.dirname, '../../layouts/default.vue')
  const layoutSource = readFileSync(layoutFile, 'utf8')

  function mountLayoutHead(opts: { path: string; pageTitle: Vue.Ref<string | null>; brandingName: Vue.Ref<string | null>; error: Vue.Ref<unknown> }) {
    const descriptor = parse(layoutSource, { filename: layoutFile }).descriptor
    const compiled = compileScript(descriptor, { id: 'layout-title', inlineTemplate: false }).content
      .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
      .replace(/import\.meta\.client/g, 'true')
      .replace('export default', 'return')
    const js = ts.transpileModule(compiled, {
      compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None },
    }).outputText
    const route = Vue.reactive({ path: opts.path, meta: {} })
    let headGetter: (() => { title?: string; htmlAttrs?: Record<string, unknown> }) | null = null
    const bindings: Record<string, unknown> = {
      _defineComponent: Vue.defineComponent,
      ref: Vue.ref, computed: Vue.computed, watch: Vue.watch, nextTick: Vue.nextTick,
      useRoute: () => route,
      useI18n: () => ({ t, te: (key: string) => key in messages, localeProperties: Vue.ref({ dir: 'rtl' }) }),
      useHead: (fn: typeof headGetter) => { headGetter = fn },
      useBranding: () => ({ branding: Vue.computed(() => opts.brandingName.value ? { name: opts.brandingName.value } : null) }),
      useError: () => opts.error,
      useHydrated: () => Vue.ref(true),
      provideShellModel: () => ({ rail: Vue.ref({ all: [{ id: 'projects', labelKey: 'nav.projects', to: '/projects' }] }), activeModule: Vue.ref('projects') }),
      provideApplicationNavigation: () => undefined,
      useAssistantSheet: () => ({ shown: Vue.ref(false) }),
      useCallChipHost: () => undefined,
      AppDrawer: {}, AppSidebar: {}, AppTabBar: {}, AppTopBar: {}, SettingsMobileNav: {}, SetupWizardModal: {}, SlideOverHost: {}, ShellNoticeBar: {},
      useSetupWizard: () => ({ openWizard: () => undefined }),
    useShellNotice: () => ({ notice: Vue.ref(null), dismiss: () => undefined }),
      usePageHeaderTitle: () => opts.pageTitle,
      shellBreadcrumb: () => [],
      shellDocumentTitle,
      appScopeFor: () => 'projects',
      providePageTrail: () => undefined,
      providePageApp: () => undefined,
    }
    const component = new Function(...Object.keys(bindings), js)(...Object.values(bindings))
    component.setup!({}, { expose: () => {}, attrs: {}, slots: {}, emit: () => {} })
    return { route, head: () => headGetter!() }
  }

  it('updates <title> reactively across routes and page titles and yields to error.vue on active route errors', () => {
    const pageTitle = Vue.ref<string | null>('مهمة #42')
    const brandingName = Vue.ref<string | null>('شركة النخبة')
    const error = Vue.ref<unknown>(null)
    const { route, head } = mountLayoutHead({ path: '/projects/4/tasks/42', pageTitle, brandingName, error })

    expect(head().title).toBe('مهمة #42 · شركة النخبة')
    expect(head().htmlAttrs).toEqual({ 'data-app': 'projects' })

    pageTitle.value = null
    route.path = '/notifications'
    expect(head().title).toBe('الإشعارات · شركة النخبة')

    error.value = { statusCode: 404 }
    expect(head().title).toBeUndefined()
  })
})
