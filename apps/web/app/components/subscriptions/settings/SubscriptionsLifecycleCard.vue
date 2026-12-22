<script setup lang="ts">
import { SUBSCRIPTIONS_SETTINGS_RANGES, type SubscriptionsSettings } from '@liwan/contracts'
import { useSubscriptionsSettingsCard } from '@/composables/subscriptions/useSubscriptionsSettingsCard'

// How long an unpaid subscription waits: the grace days after a payment falls due before it is suspended, and the
// suspension days before a suspended subscription ends by itself. A date already set on a subscription never moves when
// these change; they count from the day the clock starts on a subscription.
const props = defineProps<{ settings: SubscriptionsSettings; canEdit: boolean; reloadSettings: () => Promise<SubscriptionsSettings> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const FIELDS = ['grace_days', 'suspension_days'] as const
const { draft, state, save, revert, reload, refusedField } = useSubscriptionsSettingsCard(FIELDS, { settings: () => props.settings, reload: () => props.reloadSettings() })
const empty = (field: typeof FIELDS[number]) => (draft.value[field] as number | null) === null
const numberError = (field: typeof FIELDS[number]) => {
  if (empty(field)) return t('subscriptions.settings.numberRequired')
  const [min, max] = SUBSCRIPTIONS_SETTINGS_RANGES[field]
  return refusedField.value === field ? t('subscriptions.settings.numberInvalid', { min, max }) : undefined
}
const submit = () => FIELDS.some(empty) ? undefined : save()
const locked = computed(() => !hydrated.value || !props.canEdit || state.value.saving || state.value.reloading)
</script>

<template>
  <SharedSettingsCard id="lifecycle" v-bind="state" :title="t('subscriptions.settings.lifecycle.title')" :description="t('subscriptions.settings.lifecycle.hint')" :can-edit="canEdit" @save="submit" @revert="revert" @reload="reload">
    <div class="liwan-auto-grid [--liwan-auto-grid-min:14rem]">
      <UFormField :label="t('subscriptions.settings.lifecycle.graceDays')" :help="t('subscriptions.settings.lifecycle.graceDaysHint')" :error="numberError('grace_days')">
        <UInputNumber v-model="draft.grace_days" class="w-full" :min="SUBSCRIPTIONS_SETTINGS_RANGES.grace_days[0]" :max="SUBSCRIPTIONS_SETTINGS_RANGES.grace_days[1]" :step="1" :disabled="locked" data-testid="subscriptions-grace-days" />
      </UFormField>
      <UFormField :label="t('subscriptions.settings.lifecycle.suspensionDays')" :help="t('subscriptions.settings.lifecycle.suspensionDaysHint')" :error="numberError('suspension_days')">
        <UInputNumber v-model="draft.suspension_days" class="w-full" :min="SUBSCRIPTIONS_SETTINGS_RANGES.suspension_days[0]" :max="SUBSCRIPTIONS_SETTINGS_RANGES.suspension_days[1]" :step="1" :disabled="locked" data-testid="subscriptions-suspension-days" />
      </UFormField>
    </div>
  </SharedSettingsCard>
</template>
