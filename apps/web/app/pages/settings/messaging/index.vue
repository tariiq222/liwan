<script setup lang="ts">
import type { IconTint } from '@liwan/ui/app/types/shell'
import MailDomainCard from '@/components/settings/MailDomainCard.vue'
import MessageTemplatesListCard from '@/components/settings/MessageTemplatesListCard.vue'
import { visibleSettingsPages } from '@/composables/nav/shellModules'
import { isCustomerCommercialEnabled } from '@/utils/accessPolicy'

// The messaging & communications domain: automated reminders across applications, tenant mail domain (SaaS only, R8),
// SMS/outbound communications, customer channels, internal chat, and response working hours. Links to application
// settings are gated purely on visibleSettingsPages metadata with zero cross-app imports (R3).
type MessagingTabId = 'reminders' | 'channels' | 'settings'
interface MessagingRow {
  id: string
  titleKey: string
  summaryKey: string
  icon: string
  tint: IconTint
  to: string
  testId: string
}

const route = useRoute()
const hydrated = useHydrated()
const { t } = useI18n()
const { me } = useMe()
const { can } = useAccess()
const { shows } = useSettingsPage('messaging')
const { title, description, buildTabs } = useSettingsDomain('messaging')

const visiblePages = computed(() => visibleSettingsPages(me.value))
const hasVisiblePage = (pageId: string) => visiblePages.value.some(entry => entry.page.id === pageId)
const hasVisiblePart = (pageId: string, partId: string) =>
  visiblePages.value.some(entry => entry.page.id === pageId && entry.parts.some(part => part.id === partId))

// R8: tenant mail domain is SaaS-only (hidden in non_saas) and requires mail.domain.manage.
const mailShown = computed(() => shows('mail') && can('mail.domain.manage') && isCustomerCommercialEnabled(me.value) && me.value?.commercial?.mode === 'saas')
const hasInboxChannels = computed(() => hasVisiblePart('inbox', 'channels'))
const hasChat = computed(() => hasVisiblePage('chat'))
const hasWorkingHours = computed(() => hasVisiblePart('inbox', 'working-hours'))

const reminderRows = computed<MessagingRow[]>(() => {
  const rows: MessagingRow[] = []
  if (hasVisiblePart('finance', 'approvals')) {
    rows.push({
      id: 'finance-reminders',
      titleKey: 'settings.domains.messaging.rows.financeReminders.title',
      summaryKey: 'settings.domains.messaging.rows.financeReminders.summary',
      icon: 'i-lucide-receipt',
      tint: 'emerald',
      to: '/settings/apps/finance?tab=compliance#payment-reminders',
      testId: 'messaging-row-finance-reminders',
    })
  }
  if (hasVisiblePart('subscriptions', 'notices')) {
    rows.push({
      id: 'subscriptions-notices',
      titleKey: 'settings.domains.messaging.rows.subscriptionNotices.title',
      summaryKey: 'settings.domains.messaging.rows.subscriptionNotices.summary',
      icon: 'i-lucide-repeat',
      tint: 'blue',
      to: '/settings/apps/subscriptions#notices',
      testId: 'messaging-row-subscriptions-notices',
    })
  }
  if (hasVisiblePart('projects', 'project-reminders')) {
    rows.push({
      id: 'project-reminders',
      titleKey: 'settings.domains.messaging.rows.projectReminders.title',
      summaryKey: 'settings.domains.messaging.rows.projectReminders.summary',
      icon: 'i-lucide-folder-kanban',
      tint: 'indigo',
      to: '/settings/apps/projects?tab=reminders#project-reminders',
      testId: 'messaging-row-project-reminders',
    })
  }
  if (hasVisiblePage('appointments')) {
    rows.push({
      id: 'appointment-reminders',
      titleKey: 'settings.domains.messaging.rows.appointmentReminders.title',
      summaryKey: 'settings.domains.messaging.rows.appointmentReminders.summary',
      icon: 'i-lucide-calendar-clock',
      tint: 'violet',
      to: '/settings/apps/appointments',
      testId: 'messaging-row-appointment-reminders',
    })
  }
  if (hasVisiblePart('inbox', 'auto-messages')) {
    rows.push({
      id: 'inbox-automation',
      titleKey: 'settings.domains.messaging.rows.inboxAutomation.title',
      summaryKey: 'settings.domains.messaging.rows.inboxAutomation.summary',
      icon: 'i-lucide-bot',
      tint: 'teal',
      to: '/settings/apps/inbox?tab=replies#auto-messages',
      testId: 'messaging-row-inbox-automation',
    })
  }
  return rows
})

const generalRows = computed<MessagingRow[]>(() => {
  const rows: MessagingRow[] = []
  if (hasChat.value) {
    rows.push({
      id: 'chat',
      titleKey: 'settings.domains.messaging.rows.chat.title',
      summaryKey: 'settings.domains.messaging.rows.chat.summary',
      icon: 'i-lucide-messages-square',
      tint: 'indigo',
      to: '/settings/apps/chat',
      testId: 'messaging-row-chat',
    })
  }
  if (hasWorkingHours.value) {
    rows.push({
      id: 'working-hours',
      titleKey: 'settings.domains.messaging.rows.workingHours.title',
      summaryKey: 'settings.domains.messaging.rows.workingHours.summary',
      icon: 'i-lucide-clock',
      tint: 'teal',
      to: '/settings/apps/inbox/working-hours',
      testId: 'messaging-row-working-hours',
    })
  }
  return rows
})

const hasRemindersTab = computed(() => reminderRows.value.length > 0 || shows('templates'))
const hasChannelsTab = computed(() => mailShown.value || shows('communications') || hasInboxChannels.value)
const hasSettingsTab = computed(() => generalRows.value.length > 0)
const hasAnyMessagingEntry = computed(() => hasRemindersTab.value || hasChannelsTab.value || hasSettingsTab.value)

const visibleTabIds = computed<MessagingTabId[]>(() => [
  ...(hasRemindersTab.value ? (['reminders'] as const) : []),
  ...(hasChannelsTab.value ? (['channels'] as const) : []),
  ...(hasSettingsTab.value ? (['settings'] as const) : []),
])
const hashPart = computed(() => (hydrated.value ? (route.hash ?? '').replace(/^#/, '') : ''))
const activeTab = computed<MessagingTabId | null>(() => {
  if ((hashPart.value === 'mail' || hashPart.value === 'communications') && hasChannelsTab.value) return 'channels'
  if ((hashPart.value === 'reminders' || hashPart.value === 'templates') && hasRemindersTab.value) return 'reminders'
  if (hashPart.value === 'messaging-general' && hasSettingsTab.value) return 'settings'
  const wanted = typeof route.query?.tab === 'string' ? (route.query.tab as MessagingTabId) : null
  if (wanted && visibleTabIds.value.includes(wanted)) return wanted
  return visibleTabIds.value[0] ?? null
})
const messagingTabItems = computed(() => buildTabs([
  {
    id: 'reminders',
    labelKey: 'settings.domains.messaging.tabs.reminders',
    to: { query: { ...route.query, tab: 'reminders' }, hash: '' },
    visible: hasRemindersTab.value,
    active: activeTab.value === 'reminders',
  },
  {
    id: 'channels',
    labelKey: 'settings.domains.messaging.tabs.channels',
    to: { query: { ...route.query, tab: 'channels' }, hash: '' },
    visible: hasChannelsTab.value,
    active: activeTab.value === 'channels',
  },
  {
    id: 'settings',
    labelKey: 'settings.domains.messaging.tabs.settings',
    to: { query: { ...route.query, tab: 'settings' }, hash: '' },
    visible: hasSettingsTab.value,
    active: activeTab.value === 'settings',
  },
]))
</script>

<template>
  <SharedSettingsPage>
    <SharedPageHeader :title="title" :description="description" icon="i-lucide-mail" />
    <SharedForbiddenState v-if="!hasAnyMessagingEntry" :description="t('settings.forbidden')" />
    <template v-else>
      <SharedRouteTabs v-if="messagingTabItems.length" :items="messagingTabItems" :ariaLabel="t('settings.domains.messaging.title')" />

      <div v-if="hasRemindersTab" v-show="activeTab === 'reminders'" class="grid gap-(--liwan-gap-section)" data-testid="messaging-tab-reminders">
        <SharedSettingsNavList
          v-if="reminderRows.length > 0"
          id="reminders"
          :title="t('settings.domains.messaging.sections.remindersTitle')"
          :description="t('settings.domains.messaging.sections.remindersDescription')"
        >
          <SharedSettingsNavRow
            v-for="row in reminderRows"
            :key="row.id"
            :label="t(row.titleKey)"
            :summary="t(row.summaryKey)"
            :icon="row.icon"
            :tint="row.tint"
            :to="row.to"
            :test-id="row.testId"
          />
        </SharedSettingsNavList>
        <MessageTemplatesListCard v-if="shows('templates')" />
      </div>

      <div v-if="hasChannelsTab" v-show="activeTab === 'channels'" class="grid gap-(--liwan-gap-section)" data-testid="messaging-tab-channels">
        <MailDomainCard v-if="mailShown" />
        <SharedSettingsNavList
          v-if="shows('communications') || hasInboxChannels"
          id="communications"
          :title="t('settings.domains.messaging.sections.channelsTitle')"
          :description="t('settings.domains.messaging.sections.channelsDescription')"
        >
          <SharedSettingsNavRow
            v-if="shows('communications')"
            :label="t('settings.domains.messaging.rows.communications.title')"
            :summary="t('settings.domains.messaging.rows.communications.summary')"
            icon="i-lucide-message-square-text"
            tint="amber"
            to="/settings/integrations/communications"
            test-id="messaging-row-communications"
          />
          <SharedSettingsNavRow
            v-if="hasInboxChannels"
            :label="t('settings.domains.messaging.rows.inboxChannels.title')"
            :summary="t('settings.domains.messaging.rows.inboxChannels.summary')"
            icon="i-liwan-whatsapp"
            tint="emerald"
            to="/settings/apps/inbox?tab=channels"
            test-id="messaging-row-inbox-channels"
          />
        </SharedSettingsNavList>
      </div>

      <div v-if="hasSettingsTab" v-show="activeTab === 'settings'" class="grid gap-(--liwan-gap-section)" data-testid="messaging-tab-settings">
        <SharedSettingsNavList
          id="messaging-general"
          :title="t('settings.domains.messaging.sections.generalTitle')"
          :description="t('settings.domains.messaging.sections.generalDescription')"
        >
          <SharedSettingsNavRow
            v-for="row in generalRows"
            :key="row.id"
            :label="t(row.titleKey)"
            :summary="t(row.summaryKey)"
            :icon="row.icon"
            :tint="row.tint"
            :to="row.to"
            :test-id="row.testId"
          />
        </SharedSettingsNavList>
      </div>
    </template>
  </SharedSettingsPage>
</template>
