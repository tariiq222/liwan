<script setup lang="ts">
import { SUBSCRIPTIONS_SETTINGS_RANGES, type SubscriptionsSettings } from '@liwan/contracts'
import { useSubscriptionsSettingsCard } from '@/composables/subscriptions/useSubscriptionsSettingsCard'

// What the customer gets by mail: each subscription invoice once it is paid, and the notices before the founding period ends
// and before a suspension ends, each at two moments counted in days before: the first notice is always earlier than the
// second (0 turns the second off). The seller's own bell does not depend on this switch.
const props = defineProps<{ settings: SubscriptionsSettings; canEdit: boolean; reloadSettings: () => Promise<SubscriptionsSettings> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const FIELDS = ['customer_notices_enabled', 'founding_notice_days_first', 'founding_notice_days_second', 'suspension_notice_days_first', 'suspension_notice_days_second'] as const
type DaysField = Exclude<typeof FIELDS[number], 'customer_notices_enabled'>
const { draft, state, save, revert, reload, refusedField } = useSubscriptionsSettingsCard(FIELDS, { settings: () => props.settings, reload: () => props.reloadSettings() })
const DAYS_FIELDS: DaysField[] = ['founding_notice_days_first', 'founding_notice_days_second', 'suspension_notice_days_first', 'suspension_notice_days_second']
const empty = (field: DaysField) => (draft.value[field] as number | null) === null
// The first notice is earlier than the second: the server refuses a pair that is not, naming the first field.
const outOfOrder = (first: DaysField, second: DaysField) => !empty(first) && !empty(second) && draft.value[first] <= draft.value[second]
const numberError = (field: DaysField, pair?: [DaysField, DaysField]) => {
  if (empty(field)) return t('subscriptions.settings.numberRequired')
  const [min, max] = SUBSCRIPTIONS_SETTINGS_RANGES[field]
  if (pair && field === pair[0] && outOfOrder(...pair)) return t('subscriptions.settings.notices.order')
  return refusedField.value === field ? t('subscriptions.settings.numberInvalid', { min, max }) : undefined
}
const FOUNDING: [DaysField, DaysField] = ['founding_notice_days_first', 'founding_notice_days_second']
const SUSPENSION: [DaysField, DaysField] = ['suspension_notice_days_first', 'suspension_notice_days_second']
const submit = () => DAYS_FIELDS.some(empty) || outOfOrder(...FOUNDING) || outOfOrder(...SUSPENSION) ? undefined : save()
const locked = computed(() => !hydrated.value || !props.canEdit || state.value.saving || state.value.reloading)
const daysLocked = computed(() => locked.value || !draft.value.customer_notices_enabled)
</script>

<template>
  <SharedSettingsCard id="notices" v-bind="state" :title="t('subscriptions.settings.notices.title')" :description="t('subscriptions.settings.notices.hint')" :can-edit="canEdit" @save="submit" @revert="revert" @reload="reload">
    <UFormField :label="t('subscriptions.settings.notices.enabled')" :help="t('subscriptions.settings.notices.enabledHint')">
      <USwitch v-model="draft.customer_notices_enabled" :disabled="locked" :aria-label="t('subscriptions.settings.notices.enabled')" data-testid="subscriptions-notices-enabled" />
    </UFormField>
    <div class="liwan-auto-grid [--liwan-auto-grid-min:14rem]">
      <UFormField :label="t('subscriptions.settings.notices.foundingFirst')" :help="t('subscriptions.settings.notices.foundingHint')" :error="numberError('founding_notice_days_first', FOUNDING)">
        <UInputNumber v-model="draft.founding_notice_days_first" class="w-full" :min="SUBSCRIPTIONS_SETTINGS_RANGES.founding_notice_days_first[0]" :max="SUBSCRIPTIONS_SETTINGS_RANGES.founding_notice_days_first[1]" :step="1" :disabled="daysLocked" data-testid="subscriptions-founding-first" />
      </UFormField>
      <UFormField :label="t('subscriptions.settings.notices.foundingSecond')" :error="numberError('founding_notice_days_second')">
        <UInputNumber v-model="draft.founding_notice_days_second" class="w-full" :min="SUBSCRIPTIONS_SETTINGS_RANGES.founding_notice_days_second[0]" :max="SUBSCRIPTIONS_SETTINGS_RANGES.founding_notice_days_second[1]" :step="1" :disabled="daysLocked" data-testid="subscriptions-founding-second" />
      </UFormField>
      <UFormField :label="t('subscriptions.settings.notices.suspensionFirst')" :help="t('subscriptions.settings.notices.suspensionHint')" :error="numberError('suspension_notice_days_first', SUSPENSION)">
        <UInputNumber v-model="draft.suspension_notice_days_first" class="w-full" :min="SUBSCRIPTIONS_SETTINGS_RANGES.suspension_notice_days_first[0]" :max="SUBSCRIPTIONS_SETTINGS_RANGES.suspension_notice_days_first[1]" :step="1" :disabled="daysLocked" data-testid="subscriptions-suspension-first" />
      </UFormField>
      <UFormField :label="t('subscriptions.settings.notices.suspensionSecond')" :error="numberError('suspension_notice_days_second')">
        <UInputNumber v-model="draft.suspension_notice_days_second" class="w-full" :min="SUBSCRIPTIONS_SETTINGS_RANGES.suspension_notice_days_second[0]" :max="SUBSCRIPTIONS_SETTINGS_RANGES.suspension_notice_days_second[1]" :step="1" :disabled="daysLocked" data-testid="subscriptions-suspension-second" />
      </UFormField>
    </div>
  </SharedSettingsCard>
</template>
