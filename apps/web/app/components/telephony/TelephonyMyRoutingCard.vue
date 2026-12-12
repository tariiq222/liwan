<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { TelephonyMyRoutingSchema, TelephonyMyRoutingWriteSchema, type TelephonyMyRouting, type TelephonyMyRoutingWrite } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'

/** Personal preferences belong to the signed-in employee's active extension in this company. */
const props = defineProps<{ canEdit: boolean }>()
const { t } = useI18n()
const { $api } = useApi()
const hydrated = useHydrated()
const queryClient = useQueryClient()
const queryKey = ['telephony', 'my-routing'] as const
const routing = useQuery<TelephonyMyRouting>({
  queryKey,
  enabled: () => props.canEdit,
  refetchInterval: query => query.state.data?.pending ? 3_000 : false,
  retry: (attempt, error) => !(error instanceof ApiError && [403, 404].includes(error.status)) && attempt < 1,
  queryFn: ({ signal }) => $api<TelephonyMyRouting>('/api/v1/telephony/my-routing', { schema: TelephonyMyRoutingSchema, signal }),
})
interface Draft { doNotDisturb: boolean; ringSeconds: string; dndDestination: string; noAnswerDestination: string }
const destinationValue = (value: TelephonyMyRoutingWrite['dndDestination']) => value ? `${value.type}:${value.id}` : 'none'
const read = (value: TelephonyMyRouting | null): Draft => ({
  doNotDisturb: value?.doNotDisturb ?? false,
  ringSeconds: String(value?.ringSeconds ?? 20),
  dndDestination: destinationValue(value?.dndDestination ?? null),
  noAnswerDestination: destinationValue(value?.noAnswerDestination ?? null),
})
const denied = ref(false)
const invalid = ref(false)
const options = computed(() => [
  { value: 'none', label: t('telephony.routing.noForwarding') },
  ...(routing.data.value?.extensions ?? []).filter(item => item.id !== routing.data.value?.extension.id).map(item => ({ value: `extension:${item.id}`, label: t('telephony.routing.extensionOption', { number: item.number, name: item.userName ?? '' }) })),
  ...(routing.data.value?.queues ?? []).map(item => ({ value: `queue:${item.id}`, label: t('telephony.routing.queueOption', { number: item.number, name: item.name }) })),
])
function destination(value: string): TelephonyMyRoutingWrite['dndDestination'] {
  if (value === 'none') return null
  if (!options.value.some(item => item.value === value)) throw new ApiError(422, 'invalid', t('telephony.routing.invalid'))
  const [type, id] = value.split(':')
  if (type !== 'extension' && type !== 'queue') throw new ApiError(422, 'invalid', t('telephony.routing.invalid'))
  return { type, id: Number(id) }
}
const { draft, state, save, revert, reload } = useSettingsForm<TelephonyMyRouting | null, Draft>({
  source: () => routing.data.value ?? null,
  read,
  save: async values => {
    invalid.value = false
    try {
      const parsed = TelephonyMyRoutingWriteSchema.safeParse({
        doNotDisturb: values.doNotDisturb,
        ringSeconds: Number(values.ringSeconds),
        dndDestination: destination(values.dndDestination),
        noAnswerDestination: destination(values.noAnswerDestination),
      })
      if (!parsed.success) throw new ApiError(422, 'invalid', t('telephony.routing.invalid'))
      const saved = await $api('/api/v1/telephony/my-routing', { method: 'PATCH', body: parsed.data, schema: TelephonyMyRoutingSchema })
      queryClient.setQueryData(queryKey, saved)
      return saved
    } catch (error) {
      if (error instanceof ApiError && error.status === 403) denied.value = true
      if (error instanceof ApiError && error.status === 422) invalid.value = true
      throw error
    }
  },
  reload: async () => {
    const result = await routing.refetch()
    if (result.isError) throw result.error
    return result.data ?? null
  },
})
function setRingSeconds(value: string | number | null | undefined) {
  draft.value.ringSeconds = value == null ? '' : String(value)
}
const destinationError = (value: string) => invalid.value && !options.value.some(item => item.value === value) ? t('telephony.routing.invalid') : undefined
const ringError = computed(() => {
  const seconds = Number(draft.value.ringSeconds)
  return invalid.value && (!Number.isInteger(seconds) || seconds < 5 || seconds > 60) ? t('telephony.routing.invalid') : undefined
})
const unassigned = computed(() => routing.error.value instanceof ApiError && routing.error.value.status === 404)
const forbidden = computed(() => !props.canEdit || (routing.error.value instanceof ApiError && routing.error.value.status === 403))
const locked = computed(() => !hydrated.value || !props.canEdit || denied.value || !routing.data.value || state.value.saving || state.value.reloading || state.value.conflict)
async function saveRouting() { if (!locked.value) await save() }
</script>

<template>
  <SharedForbiddenState v-if="forbidden" data-testid="routing-forbidden" />
  <SharedEmptyState v-else-if="unassigned" bordered icon="i-lucide-headset" :title="t('telephony.routing.unassigned')" :description="t('telephony.routing.unassignedHint')" data-testid="routing-unassigned" />
  <SharedPageState v-else :loading="routing.isLoading.value" :error="routing.data.value ? null : routing.error.value" @retry="routing.refetch()">
    <template v-if="routing.data.value">
      <SharedSettingsCard id="my-routing" v-bind="state" :title="t('telephony.routing.extensionTitle', { number: routing.data.value.extension.number })" :description="t('telephony.routing.scope')" :can-edit="canEdit && !denied" data-testid="routing-card" @save="saveRouting" @revert="revert" @reload="reload">
        <template #actions>
          <SharedStatusBadge v-if="routing.error.value" tone="warning" :label="t('telephony.routing.statusUnknown')" />
          <SharedStatusBadge v-else-if="routing.data.value.pending" tone="warning" :label="t('telephony.routing.pending')" />
          <SharedStatusBadge v-else tone="success" :label="t('telephony.routing.synced')" />
        </template>
        <UAlert v-if="routing.error.value" color="warning" variant="subtle" icon="i-lucide-refresh-cw" :description="t('telephony.routing.refreshFailed')" data-testid="routing-refresh-failed">
          <template #actions><UButton color="neutral" variant="outline" :label="t('app.retry')" :disabled="!hydrated || routing.isFetching.value" @click="routing.refetch()" /></template>
        </UAlert>
        <UAlert v-else-if="routing.data.value.pending" color="warning" variant="subtle" icon="i-lucide-clock" :description="t('telephony.routing.pendingHint')" role="status" data-testid="routing-pending" />
        <p v-else class="text-sm text-muted" role="status" data-testid="routing-synced">{{ t(routing.data.value.doNotDisturb ? 'telephony.routing.dndApplied' : 'telephony.routing.callsEnabled') }}</p>
        <SharedSettingRow :label="t('telephony.routing.dnd')" :description="t('telephony.routing.dndHint')">
          <USwitch v-model="draft.doNotDisturb" :aria-label="t('telephony.routing.dnd')" :disabled="locked" data-testid="routing-dnd" />
        </SharedSettingRow>
        <div class="liwan-auto-grid liwan-field-grid liwan-setting-fields">
          <UFormField name="dndDestination" :label="t('telephony.routing.dndDestination')" :description="t('telephony.routing.dndDestinationHint')" :error="destinationError(draft.dndDestination)">
            <USelect v-model="draft.dndDestination" :items="options" :disabled="locked" class="w-full" data-testid="routing-dnd-destination" />
          </UFormField>
          <UFormField name="noAnswerDestination" :label="t('telephony.routing.noAnswerDestination')" :description="t('telephony.routing.noAnswerHint')" :error="destinationError(draft.noAnswerDestination)">
            <USelect v-model="draft.noAnswerDestination" :items="options" :disabled="locked" class="w-full" data-testid="routing-no-answer-destination" />
          </UFormField>
          <UFormField v-if="draft.noAnswerDestination !== 'none'" name="ringSeconds" :label="t('telephony.routing.ringSeconds')" :description="t('telephony.routing.ringSecondsHint')" :error="ringError">
            <UInput :model-value="draft.ringSeconds" type="number" inputmode="numeric" :min="5" :max="60" :step="1" dir="ltr" :disabled="locked" class="w-full" data-testid="routing-ring-seconds" @update:model-value="setRingSeconds" />
          </UFormField>
        </div>
      </SharedSettingsCard>
    </template>
  </SharedPageState>
</template>
