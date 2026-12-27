<script setup lang="ts">
import { useQueryClient } from '@tanstack/vue-query'
import { TelephonySettingsSchema, type TelephonyAgentStatusPolicy, type TelephonyQueueStrategy, type TelephonySettings } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'
import {
  rangeOf,
  TELEPHONY_SETTINGS_KEY,
  UNREAD_TELEPHONY_SETTINGS,
  useTelephonyOptionsQuery,
  useTelephonySettingsQuery,
} from '@/composables/telephony/queuePresentation'

/*
 * The queue and agent settings of the telephony settings: what a new queue starts with, the timing every queue shares,
 * when an abandoned call counts, and who changes an agent's status. One policy per database, like recording: the server
 * refuses (403) a manager outside the root company, and the card then stays read-only and says who may change it.
 */
const props = defineProps<{ id: string; canEdit: boolean }>()
const { t } = useI18n()
const { $api } = useApi()
const hydrated = useHydrated()
const { locked: supportLocked, reason: supportReason } = useApprovalSettingsLock()
const queryClient = useQueryClient()
const settings = useTelephonySettingsQuery()
const optionsQuery = useTelephonyOptionsQuery()
const options = computed(() => optionsQuery.data.value)

const read = (source: TelephonySettings) => ({
  queueDefaultStrategy: source.queueDefaultStrategy,
  queueDefaultHoldMusic: source.queueDefaultHoldMusic,
  queueDefaultMaxWaitingCallers: source.queueDefaultMaxWaitingCallers,
  queueRingSeconds: source.queueRingSeconds,
  queueWrapUpSeconds: source.queueWrapUpSeconds,
  abandonedThresholdSeconds: source.abandonedThresholdSeconds,
  agentStatusPolicy: source.agentStatusPolicy,
  agentAutoUnavailableMissedCalls: source.agentAutoUnavailableMissedCalls,
})

const denied = ref(false)

const { draft, state, save, revert, reload } = useSettingsForm<TelephonySettings, ReturnType<typeof read>>({
  source: () => settings.data.value ?? UNREAD_TELEPHONY_SETTINGS,
  read,
  save: async ({ agentStatusPolicy, ...values }) => {
    // A locked save leaves the policy out: these settings carry no revision, so an old page would send its old value back.
    const body = supportLocked.value ? values : { ...values, agentStatusPolicy }
    try {
      const saved = await $api('/api/v1/telephony/settings', { method: 'PATCH', body, schema: TelephonySettingsSchema })
      queryClient.setQueryData(TELEPHONY_SETTINGS_KEY, saved)
      return saved
    } catch (error) {
      if (error instanceof ApiError && error.status === 403) denied.value = true
      throw error
    }
  },
  reload: async () => {
    const result = await settings.refetch()
    if (result.isError) throw result.error
    return result.data ?? UNREAD_TELEPHONY_SETTINGS
  },
})

const ready = computed(() => settings.data.value !== undefined && options.value !== undefined)
const loadError = computed(() => (ready.value ? null : settings.error.value ?? optionsQuery.error.value))
function retry() {
  void settings.refetch()
  void optionsQuery.refetch()
}

const locked = computed(() => !hydrated.value || !props.canEdit || denied.value || state.value.saving || state.value.reloading)
const cardState = computed(() => ({ ...state.value, message: denied.value ? t('telephony.settings.queueSettingsForbidden') : state.value.message }))
const strategyOptions = computed(() => (options.value?.enums.strategy ?? []).map(value => ({
  value,
  label: t(`telephony.queue.strategy.${value}`),
  description: t(`telephony.queue.strategyHint.${value}`),
})))
const holdMusicItems = computed(() => (options.value?.enums.holdMusic ?? []).map(value => ({ value, label: t(`telephony.queue.holdMusic.${value}`) })))
const policyOptions = computed(() => (options.value?.enums.agentStatusPolicy ?? []).map(value => ({
  value,
  label: t(`telephony.settings.agentStatusPolicy.${value}`),
  description: t(`telephony.settings.agentStatusPolicyHint.${value}`),
})))
const NUMBER_FIELDS = [
  'queueRingSeconds',
  'queueWrapUpSeconds',
  'queueDefaultMaxWaitingCallers',
  'abandonedThresholdSeconds',
  'agentAutoUnavailableMissedCalls',
] as const
</script>

<template>
  <SharedSettingsCard
    :id="id"
    v-bind="cardState"
    :title="t('telephony.settings.queueSettings')"
    :description="t('telephony.settings.queueSettingsHint')"
    :can-edit="canEdit"
    data-testid="telephony-queue-settings-card"
    @save="save"
    @revert="revert"
    @reload="reload"
  >
    <SharedPageState :loading="!hydrated || (!ready && !loadError)" :error="loadError" @retry="retry">
      <SharedSettingRow stacked :label="t('telephony.settings.queueDefaultStrategy')" :description="t('telephony.settings.queueDefaultStrategyHint')">
        <SharedOptionCards
          :model-value="draft.queueDefaultStrategy"
          :options="strategyOptions"
          :label="t('telephony.settings.queueDefaultStrategy')"
          :disabled="locked"
          data-testid="telephony-queue-default-strategy"
          @update:model-value="draft.queueDefaultStrategy = $event as TelephonyQueueStrategy"
        />
      </SharedSettingRow>
      <SharedSettingRow stacked :label="t('telephony.settings.agentStatusPolicyLabel')" :description="t('telephony.settings.agentStatusPolicyDescription')" :disabled-reason="supportReason">
        <SharedOptionCards
          :model-value="draft.agentStatusPolicy"
          :options="policyOptions"
          :label="t('telephony.settings.agentStatusPolicyLabel')"
          :disabled="locked || supportLocked"
          data-testid="telephony-agent-status-policy"
          @update:model-value="draft.agentStatusPolicy = $event as TelephonyAgentStatusPolicy"
        />
      </SharedSettingRow>
      <div class="liwan-auto-grid liwan-field-grid liwan-setting-fields">
        <UFormField :label="t('telephony.settings.queueDefaultHoldMusic')" name="queue-default-hold-music">
          <USelect v-model="draft.queueDefaultHoldMusic" :items="holdMusicItems" class="w-full" :disabled="locked" data-testid="telephony-queue-default-hold-music" />
        </UFormField>
        <UFormField v-for="field in NUMBER_FIELDS" :key="field" :label="t(`telephony.settings.${field}`)" :help="t(`telephony.settings.${field}Hint`)" :name="field">
          <UInputNumber v-model="draft[field]" class="w-full" v-bind="rangeOf(options, field)" :disabled="locked" :data-testid="`telephony-setting-${field}`" />
        </UFormField>
      </div>
    </SharedPageState>
  </SharedSettingsCard>
</template>
