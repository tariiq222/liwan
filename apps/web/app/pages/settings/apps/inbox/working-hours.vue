<script setup lang="ts">
import InboxWorkingHoursForm from '@/components/inbox/InboxWorkingHoursForm.vue'
import { useInboxWritable } from '@/composables/inbox/inboxFeatures'
import { useInboxWorkingHours } from '@/composables/inbox/useInboxAutomation'
import { hasFeature } from '@/modules/registry'
import { INBOX_COMPANY_HOURS_FEATURES } from '@/modules/inbox/companyHours'
import { canReach, canReachPath } from '@/utils/accessPolicy'

// The company's working hours: the weekly grid, the timezone and the holidays that decide when the "away" message and
// the rules' hours conditions apply. A department may have its own hours (its edit form in the inbox settings).
const { t } = useI18n()
const hydrated = useHydrated()
const { me } = useMe()
const query = useInboxWorkingHours()
// The route's own rule decides who reads; changing the hours also needs the application and one module writable.
const readable = computed(() => ['inbox.automation.manage', 'inbox.settings.manage']
  .some(capability => canReach(me.value, capability, '/settings/apps/inbox/working-hours')))
// Back goes to the inbox settings, or, for a holder they are closed to, to the messaging settings that list this page.
const back = computed(() => canReachPath(me.value, '/settings/apps/inbox')
  ? { to: '/settings/apps/inbox', label: t('inbox.title') }
  : { to: '/settings/messaging', label: t('settings.domains.messaging.title') })
const inboxWritable = useInboxWritable()
const editable = computed(() => readable.value && inboxWritable.value
  && INBOX_COMPANY_HOURS_FEATURES.some(feature => hasFeature(me.value, feature, true)))
</script>

<template>
  <SharedRecordPage
    :title="t('inbox.automation.hours.title')"
    :back-to="back.to"
    :back-label="back.label"
    :loading="readable && query.isPending.value"
    :error="readable ? query.error.value : undefined"
    @retry="hydrated && query.refetch()"
  >
    <SharedForbiddenState v-if="!readable" />
    <InboxWorkingHoursForm v-else-if="query.data.value" :hours="query.data.value" :readonly="!editable" />
  </SharedRecordPage>
</template>
