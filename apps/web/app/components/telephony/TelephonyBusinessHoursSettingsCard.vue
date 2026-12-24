<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { TelephonyBusinessHoursSchema, TelephonyBusinessHoursWriteSchema, type TelephonyBusinessHours } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'
import { businessHoursDraft, businessHoursWrite, type BusinessHoursDraft } from '@/composables/telephony/businessHoursDraft'
import { destinationIncomplete, extensionItems } from '@/composables/telephony/destinationDraft'
import { TELEPHONY_QUEUES_FEATURE, useTelephonyExtensionsQuery, useTelephonyQueuesQuery } from '@/composables/telephony/queuePresentation'
import { TELEPHONY_LINES_KEY } from '@/composables/telephony/linePresentation'
import { hasFeature } from '@/modules/registry'
import TelephonyBusinessHoursFields from './TelephonyBusinessHoursFields.vue'

/*
 * `withdrawn`: the tenant lost the business-hours feature. The card then shows nothing unless a closed destination is
 * still stored, shows the stored schedule read-only and offers one reduction: turning business hours off.
 */
const props = defineProps<{ id: string; canEdit: boolean; withdrawn?: boolean }>()
const { t } = useI18n()
const { $api } = useApi()
const { me } = useMe()
const hydrated = useHydrated()
const queryClient = useQueryClient()
const queryKey = ['telephony', 'business-hours'] as const
const unread: TelephonyBusinessHours = { timezone: 'UTC', weekly: [], exceptions: [], closedDestination: null }
const settings = useQuery({
  queryKey,
  queryFn: ({ signal }) => $api('/api/v1/telephony/business-hours', { schema: TelephonyBusinessHoursSchema, signal }),
})
const extensionsQuery = useTelephonyExtensionsQuery()
const queuesEnabled = computed(() => hasFeature(me.value, TELEPHONY_QUEUES_FEATURE))
const queuesQuery = useTelephonyQueuesQuery(queuesEnabled)
const denied = ref(false)
const confirming = ref(false)
const disabling = ref(false)
const failure = ref('')
const { draft, state, save, revert, reload } = useSettingsForm<TelephonyBusinessHours, BusinessHoursDraft>({
  source: () => settings.data.value ?? unread,
  read: businessHoursDraft,
  save: async (values) => {
    const parsed = TelephonyBusinessHoursWriteSchema.safeParse(businessHoursWrite(values))
    if (!parsed.success || destinationIncomplete(values.closedDestination)) throw new ApiError(422, 'invalid', t('telephony.hours.invalid'))
    try {
      const saved = await $api('/api/v1/telephony/business-hours', { method: 'PUT', body: parsed.data, schema: TelephonyBusinessHoursSchema })
      queryClient.setQueryData(queryKey, saved)
      return saved
    } catch (error) {
      if (error instanceof ApiError && error.status === 403) denied.value = true
      throw error
    }
  },
  reload: async () => {
    const result = await settings.refetch()
    if (result.isError) throw result.error
    return result.data ?? unread
  },
})
const locked = computed(() => !hydrated.value || props.withdrawn || !props.canEdit || denied.value || !settings.data.value || state.value.saving || state.value.reloading || state.value.conflict)
const extensionOptions = computed(() => extensionItems(extensionsQuery.data.value?.items ?? [], settings.data.value?.closedDestination?.extension ? [settings.data.value.closedDestination.extension] : []))
const queueOptions = computed(() => {
  const stored = settings.data.value?.closedDestination?.queue
  const items = (queuesQuery.data.value?.items ?? [])
    .filter(queue => queue.active || String(queue.id) === draft.value.closedDestination.queueId)
    .map(queue => ({ value: String(queue.id), label: `${queue.number} · ${queue.name}` }))
  if (stored && !items.some(item => item.value === String(stored.id))) items.push({ value: String(stored.id), label: stored.name })
  return items
})
const shown = computed(() => !props.withdrawn || Boolean(settings.data.value?.closedDestination))
function saveHours() {
  if (!locked.value) void save()
}
async function disable() {
  if (!hydrated.value || !props.canEdit || disabling.value) return
  failure.value = ''
  disabling.value = true
  try {
    const stored = await $api('/api/v1/telephony/business-hours/disable', { method: 'POST', body: {}, schema: TelephonyBusinessHoursSchema })
    queryClient.setQueryData(queryKey, stored)
    await queryClient.invalidateQueries({ queryKey: TELEPHONY_LINES_KEY })
  } catch (error) {
    failure.value = error instanceof ApiError ? error.message : t('errors.generic')
  } finally {
    disabling.value = false
    confirming.value = false
  }
}
</script>

<template>
  <SharedSettingsCard v-if="shown" :id="id" v-bind="state" :message="failure || state.message" :title="t('telephony.hours.title')" :description="t('telephony.hours.hint')" :can-edit="canEdit && !denied && !withdrawn" data-testid="telephony-hours-card" @save="saveHours" @revert="revert" @reload="reload">
    <SharedPageState :loading="settings.isLoading.value" :error="settings.data.value ? null : settings.error.value" @retry="settings.refetch">
      <UAlert v-if="withdrawn" color="warning" variant="subtle" icon="i-lucide-info" :description="t('telephony.hours.withdrawnNotice')" data-testid="telephony-hours-withdrawn" />
      <TelephonyBusinessHoursFields v-model="draft" :extensions="extensionOptions" :queues="queueOptions" :queues-enabled="queuesEnabled" :disabled="locked" :readonly="!canEdit" />
      <template v-if="withdrawn && canEdit">
        <SharedInlineConfirm
          v-if="confirming"
          :title="t('telephony.hours.disableTitle')"
          :description="t('telephony.hours.disableDescription')"
          :confirm-label="t('telephony.hours.disableConfirm')"
          :pending="disabling"
          @confirm="disable"
          @cancel="confirming = false"
        />
        <div v-else class="flex"><UButton type="button" color="error" variant="soft" :label="t('telephony.hours.disable')" :disabled="!hydrated || disabling" data-testid="telephony-hours-disable" @click="confirming = true" /></div>
      </template>
    </SharedPageState>
  </SharedSettingsCard>
</template>
