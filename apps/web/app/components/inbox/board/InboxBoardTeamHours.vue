<script setup lang="ts">
import InboxWorkingHoursEditor from '@/components/inbox/InboxWorkingHoursEditor.vue'
import { emptyHoursDraft, hoursToDraft, type HoursDraft } from '@/composables/inbox/inboxAutomation'
import { useInboxWorkingHours } from '@/composables/inbox/useInboxAutomation'

// A team's own working hours, or null while it follows the company's. They start from the company's, so that only the
// differences are edited.
const hours = defineModel<HoursDraft | null>({ required: true })
const props = defineProps<{ disabled: boolean }>()
const { t } = useI18n()
const company = useInboxWorkingHours()
/** What was edited before the switch went off, for a switch that comes back on. */
let kept: HoursDraft | null = null

function setOwn(own: boolean) {
  if (!own) kept = hours.value
  hours.value = own ? kept ?? (company.data.value ? hoursToDraft(company.data.value) : emptyHoursDraft()) : null
}
</script>

<template>
  <div class="flex flex-col gap-3">
    <SharedSettingRow :label="t('inboxBoard.team.ownHours')" :description="t(hours ? 'inboxBoard.team.ownHoursOn' : 'inboxBoard.team.ownHoursOff')">
      <USwitch :model-value="hours !== null" :aria-label="t('inboxBoard.team.ownHours')" :disabled="props.disabled || (!hours && company.isPending.value)" data-testid="inbox-team-hours-own" @update:model-value="setOwn" />
    </SharedSettingRow>
    <InboxWorkingHoursEditor v-if="hours" v-model="hours" :disabled="props.disabled" />
  </div>
</template>
