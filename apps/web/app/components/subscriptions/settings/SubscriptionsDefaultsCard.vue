<script setup lang="ts">
import { SUBSCRIPTIONS_SETTINGS_RANGES, SubscriptionCycleSchema, type SubscriptionCycle, type SubscriptionsSettings } from '@liwan/contracts'
import { useSubscriptionsSettingsCard } from '@/composables/subscriptions/useSubscriptionsSettingsCard'

// What a new subscription starts with: the billing cycle, how many days the founding period lasts (the days before the
// first billing day), and whether a customer may hold more than one live subscription. They apply to subscriptions made
// after the change; the seller can still choose a cycle and a first billing day on each one.
const props = defineProps<{ settings: SubscriptionsSettings; canEdit: boolean; reloadSettings: () => Promise<SubscriptionsSettings> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { draft, state, save, revert, reload, refusedField } = useSubscriptionsSettingsCard(['default_cycle', 'default_founding_days', 'one_live_per_customer'] as const, { settings: () => props.settings, reload: () => props.reloadSettings() })
const [foundingMin, foundingMax] = SUBSCRIPTIONS_SETTINGS_RANGES.default_founding_days
const cycleItems = computed(() => SubscriptionCycleSchema.options.map(value => ({ value, label: t(`subscriptions.cycle.${value}`) })))
const foundingEmpty = computed(() => (draft.value.default_founding_days as number | null) === null)
const foundingError = computed(() => foundingEmpty.value ? t('subscriptions.settings.numberRequired') : refusedField.value === 'default_founding_days' ? t('subscriptions.settings.numberInvalid', { min: foundingMin, max: foundingMax }) : undefined)
const submit = () => foundingEmpty.value ? undefined : save()
const locked = computed(() => !hydrated.value || !props.canEdit || state.value.saving || state.value.reloading)
const cycle = computed<SubscriptionCycle>(() => draft.value.default_cycle)
function chooseCycle(value: string) {
  const parsed = SubscriptionCycleSchema.safeParse(value)
  if (parsed.success) draft.value.default_cycle = parsed.data
}
</script>

<template>
  <SharedSettingsCard id="defaults" v-bind="state" :title="t('subscriptions.settings.defaults.title')" :description="t('subscriptions.settings.defaults.hint')" :can-edit="canEdit" @save="submit" @revert="revert" @reload="reload">
    <UFormField :label="t('subscriptions.settings.defaults.cycle')" :help="t('subscriptions.settings.defaults.cycleHint')" :error="refusedField === 'default_cycle' ? t('subscriptions.errors.field.cycle') : undefined">
      <SharedSegmentedControl :model-value="cycle" :label="t('subscriptions.settings.defaults.cycle')" :items="cycleItems" :disabled="locked" data-testid="subscriptions-default-cycle" @update:model-value="chooseCycle" />
    </UFormField>
    <UFormField :label="t('subscriptions.settings.defaults.foundingDays')" :help="t('subscriptions.settings.defaults.foundingDaysHint')" :error="foundingError">
      <UInputNumber v-model="draft.default_founding_days" class="w-full" :min="foundingMin" :max="foundingMax" :step="1" :disabled="locked" data-testid="subscriptions-default-founding-days" />
    </UFormField>
    <UFormField :label="t('subscriptions.settings.defaults.oneLive')" :help="t('subscriptions.settings.defaults.oneLiveHint')">
      <USwitch v-model="draft.one_live_per_customer" :disabled="locked" :aria-label="t('subscriptions.settings.defaults.oneLive')" data-testid="subscriptions-one-live" />
    </UFormField>
  </SharedSettingsCard>
</template>
