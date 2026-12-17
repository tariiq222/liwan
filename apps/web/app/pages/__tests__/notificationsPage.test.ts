import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'

const file = resolve(import.meta.dirname, '../notifications.vue')
const passthrough = (tag: string) => Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h(tag, attrs, slots.default?.()) })

const SharedListPage = Vue.defineComponent({
  inheritAttrs: false,
  props: { title: String, description: String, icon: String },
  setup: (props, { attrs, slots }) => () => Vue.h('main', { ...attrs, 'data-title': props.title, 'data-description': props.description ?? '' }, slots.default?.()),
})

const SharedEmptyState = Vue.defineComponent({
  inheritAttrs: false,
  props: { title: String, description: String, icon: String, bordered: Boolean },
  setup: (props, { attrs, slots }) => () => Vue.h('div', {
    ...attrs,
    'data-testid': 'notifications-empty-state',
    'data-bordered': String(Boolean(props.bordered)),
    'data-title': props.title ?? '',
    'data-description': props.description ?? '',
  }, [slots.action?.()]),
})

const messages = {
  'notifications.title': 'الإشعارات',
  'notifications.subtitle': 'التنبيهات والتحديثات المرتبطة بأعمالك.',
  'notifications.empty': 'لا توجد إشعارات',
  'notifications.emptyHint': 'ستظهر هنا الإشارات والمهام الموكلة وتحديثات الطلبات فور وصولها.',
  'notifications.emptyFiltered': 'لا توجد إشعارات في هذا التصنيف',
  'notifications.emptyFilteredHint': 'لا توجد تنبيهات مطابقة للتصفية الحالية. اعرض الكل لمشاهدة بقية الإشعارات.',
  'notifications.filterAll': 'الكل',
  'notifications.filterUnread': 'غير المقروءة',
  'notifications.filterMentions': 'الإشارات',
  'nav.notificationsFilters': 'تصفية الإشعارات',
}

function renderNotifications({
  filter = undefined as string | undefined,
  items = [] as Array<Record<string, unknown>>,
} = {}) {
  return renderShared(file, {}, {}, {
    messages,
    stubs: {
      ...DEFAULT_STUBS,
      SharedListPage,
      SharedListCard: Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h('section', [slots.filters?.(), slots.default?.(), slots.footer?.()]) }),
      SharedPageState: passthrough('div'),
      SharedErrorState: passthrough('div'),
      SharedLoadingSkeleton: passthrough('div'),
      SharedSegmentedControl: passthrough('div'),
      SharedEmptyState,
    },
    globals: {
      useToast: () => ({ add: vi.fn() }),
      useHydrated: () => Vue.ref(true),
      useMe: () => ({ me: Vue.ref({ id: 1, tz: 'Asia/Riyadh' }) }),
      useRoute: () => ({ path: '/notifications', query: filter ? { filter } : {} }),
      useRouter: () => ({ replace: vi.fn() }),
      useRowNavigation: vi.fn(),
    },
    modules: {
      '@/composables/useApi': { ApiError: class ApiError extends Error {} },
      '@/composables/useNotifications': {
        isDigestNotification: () => false,
        isKnownNotification: () => true,
        isMeetingNotification: () => false,
        isProjectNotification: () => false,
        NOTIFICATION_PAGE_SIZE: 50,
        useMarkAllNotificationsRead: () => ({ mutateAsync: vi.fn(), isPending: Vue.ref(false) }),
        useMarkNotificationRead: () => ({ mutateAsync: vi.fn() }),
        useNotificationsPage: () => ({
          data: Vue.ref({ pages: [{ items, total: items.length, unread_count: 0 }] }),
          isLoading: Vue.ref(false),
          isFetching: Vue.ref(false),
          isFetchingNextPage: Vue.ref(false),
          hasNextPage: Vue.ref(false),
          isError: Vue.ref(false),
          isFetchNextPageError: Vue.ref(false),
          fetchNextPage: vi.fn(),
          refetch: vi.fn(),
        }),
      },
      '@/modules/surfaces': { bellKindFor: () => null },
      '@/utils/bellTitle': { declaredBellTitle: () => null },
      '@/utils/notificationPresentation': {
        formatNotificationTimestamp: () => null,
        genericNotificationText: () => ({ title: '', secondary: '' }),
        isProjectChangeNotificationKind: () => false,
        isUserWrittenNotificationKind: () => false,
        notificationBody: () => '',
      },
    },
  })
}

describe('notifications page', () => {
  it('passes a page header subtitle and renders a borderless empty state with helpful description inside SharedListCard', async () => {
    const html = await renderNotifications()
    expect(html).toContain('data-description="التنبيهات والتحديثات المرتبطة بأعمالك."')
    expect(html).toContain('data-testid="notifications-empty-state"')
    expect(html).toContain('data-bordered="false"')
    expect(html).toContain('border-0! border-none! [&amp;_p]:text-balance')
    expect(html).toContain('data-title="لا توجد إشعارات"')
    expect(html).toContain('data-description="ستظهر هنا الإشارات والمهام الموكلة وتحديثات الطلبات فور وصولها."')
  })

  it('keeps subtitle and emptyHint distinct across both Arabic and English locale files', () => {
    for (const locale of ['ar', 'en'] as const) {
      const catalog = JSON.parse(readFileSync(resolve(import.meta.dirname, `../../../i18n/locales/${locale}/notifications.json`), 'utf8')) as {
        notifications: { subtitle: string; emptyHint: string }
      }
      expect(catalog.notifications.subtitle.trim().length).toBeGreaterThan(0)
      expect(catalog.notifications.emptyHint.trim().length).toBeGreaterThan(0)
      expect(catalog.notifications.emptyHint).not.toContain(catalog.notifications.subtitle)
    }
  })

  it('shows filtered empty title and description when filter hides existing notifications', async () => {
    const html = await renderNotifications({
      filter: 'unread',
      items: [{ id: 1, kind: 'comment', is_read: true, created_at: '2026-12-01T10:00:00Z' }],
    })
    expect(html).toContain('data-title="لا توجد إشعارات في هذا التصنيف"')
    expect(html).toContain('data-description="لا توجد تنبيهات مطابقة للتصفية الحالية. اعرض الكل لمشاهدة بقية الإشعارات."')
  })
})
