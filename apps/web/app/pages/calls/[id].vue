<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { TelephonyCallDetailSchema, TelephonyRecordingLinkSchema } from '@liwan/contracts'
import { statusTag, type PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import { CALL_STATE_TONE, callDuration, callNumber, callParty, callTime, callWait, recordingAvailable } from '@/components/telephony/callPresentation'
import { ApiError } from '@/composables/useApi'
import { owningListBack } from '@/utils/recordListOrigin'

/**
 * One call of the log: who it was with (the title), the line and queue it came through, how long the caller waited,
 * the employee who took it, when it started, was answered and ended, and its recording for a reader who may listen. The back link and Escape return to the list the reader came from, with
 * its filters and page; opened directly, they return to the whole log. The recording link lives one minute, so it is
 * asked for on a click rather than on load.
 */
const { t } = useI18n()
const { $api } = useApi()
const route = useRoute()
const { me } = useMe()
const { can } = useAccess()
const hydrated = useHydrated()
const sourcePaths = useRecordListPaths(['/calls'])
const id = computed(() => Number(route.params.id))
const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)

const call = useQuery({
  queryKey: ['telephony', 'call', id],
  enabled: validId,
  queryFn: () => $api(`/api/v1/telephony/calls/${id.value}`, { schema: TelephonyCallDetailSchema }),
})
const data = computed(() => call.data.value)
// An id that is not a positive integer has no record to load: it shows the same not-found state as an unknown one.
const pageError = computed(() => call.error.value ?? (validId.value ? null : new ApiError(404, 'not_found', t('errors.generic'))))
const backTo = computed(() => owningListBack(route.query, sourcePaths.value, route.hash))
const timeZone = computed(() => me.value?.tz)
const tags = computed<PageHeaderTag[]>(() => data.value
  ? [
      { label: t(`telephony.direction.${data.value.direction}`), kind: 'category' },
      statusTag({ tone: CALL_STATE_TONE[data.value.state], label: t(`telephony.state.${data.value.state}`) }),
      ...(data.value.abandoned ? [statusTag({ tone: 'warning', label: t('telephony.calls.abandoned') })] : []),
    ]
  : [])
const number = computed(() => (data.value ? callNumber(data.value) : null))
const saveContactTo = computed(() => {
  if (!data.value || data.value.partner || !number.value?.startsWith('+') || !can('customers.manage')) return null
  return `/customers/new?phone=${encodeURIComponent(number.value)}`
})

const player = ref<string | null>(null)
const busy = ref(false)
const failed = ref<string | null>(null)
let listenGeneration = 0

watch(id, () => {
  listenGeneration += 1
  player.value = null
  failed.value = null
  busy.value = false
})

async function listen() {
  if (busy.value) return
  if (!hydrated.value || !data.value?.canListen || !recordingAvailable(data.value)) return
  const targetId = id.value
  const gen = ++listenGeneration
  busy.value = true
  failed.value = null
  try {
    const link = await $api(`/api/v1/telephony/calls/${targetId}/recording`, {
      method: 'GET',
      schema: TelephonyRecordingLinkSchema,
    })
    if (gen !== listenGeneration || id.value !== targetId) return
    player.value = link.url
  }
  catch (error) {
    if (gen !== listenGeneration || id.value !== targetId) return
    failed.value = error instanceof Error ? error.message : t('telephony.calls.noRecording')
  }
  finally {
    if (gen === listenGeneration) busy.value = false
  }
}

function onAudioError() {
  player.value = null
  failed.value = t('telephony.calls.recordingExpired')
}
</script>

<template>
  <SharedRecordPage
    :title="data ? callParty(data) : ''"
    :tags="tags"
    :back-to="backTo"
    :back-label="t('telephony.nav.calls')"
    :loading="call.isLoading.value"
    :error="pageError"
    :keep-content="!!data"
    aside-first
    @retry="call.refetch"
  >
    <!-- A bare phone number keeps its plus sign in front inside right-to-left text. -->
    <template v-if="data && callParty(data)" #title>
      <bdi :dir="data.partner ? 'auto' : 'ltr'">{{ callParty(data) }}</bdi>
    </template>

    <template v-if="saveContactTo" #actions>
      <UButton icon="i-lucide-user-plus" :to="saveContactTo" :label="t('telephony.chip.saveContact')" data-testid="call-save-contact" />
    </template>

    <template v-if="data" #aside>
      <SharedPropertiesPanel :title="t('telephony.calls.detail')">
        <SharedPropertyRow v-if="data.partner" :label="t('telephony.calls.customer')">
          <NuxtLink v-if="can('customers.read')" :to="`/customers/${data.partner.id}`" class="font-medium text-primary hover:underline" data-testid="call-customer-link">{{ data.partner.name }}</NuxtLink>
          <span v-else>{{ data.partner.name }}</span>
        </SharedPropertyRow>
        <SharedPropertyRow v-if="number" :label="t('telephony.column.number')">
          <a :href="`tel:${number}`" class="hover:underline"><bdi dir="ltr" class="tabular-nums">{{ number }}</bdi></a>
        </SharedPropertyRow>
        <SharedPropertyRow :label="t('telephony.calls.started')">
          <bdi v-if="callTime(data.startedAt, timeZone)" dir="ltr" class="tabular-nums">{{ callTime(data.startedAt, timeZone) }}</bdi>
        </SharedPropertyRow>
        <SharedPropertyRow :label="t('telephony.calls.answered')">
          <bdi v-if="callTime(data.answeredAt, timeZone)" dir="ltr" class="tabular-nums">{{ callTime(data.answeredAt, timeZone) }}</bdi>
        </SharedPropertyRow>
        <SharedPropertyRow :label="t('telephony.calls.ended')">
          <bdi v-if="callTime(data.endedAt, timeZone)" dir="ltr" class="tabular-nums">{{ callTime(data.endedAt, timeZone) }}</bdi>
        </SharedPropertyRow>
        <SharedPropertyRow :label="t('telephony.column.duration')">
          <bdi v-if="callDuration(data.durationSeconds)" dir="ltr" class="tabular-nums">{{ callDuration(data.durationSeconds) }}</bdi>
        </SharedPropertyRow>
        <SharedPropertyRow v-if="data.line" :label="t('telephony.calls.line')" :value="data.line.name" />
        <SharedPropertyRow v-if="data.queue" :label="t('telephony.calls.queue')" :value="data.queue.name" />
        <SharedPropertyRow v-if="callWait(data.waitSeconds)" :label="t('telephony.calls.waitTime')">
          <bdi dir="ltr" class="tabular-nums">{{ callWait(data.waitSeconds) }}</bdi>
        </SharedPropertyRow>
        <SharedPropertyRow :label="t('telephony.column.user')" :value="data.user?.name" />
      </SharedPropertiesPanel>
    </template>

    <SharedRecordSection v-if="data" variant="panel" :title="t('telephony.calls.recording')">
      <p v-if="!data.canListen" class="text-sm text-muted">
        {{ t('telephony.calls.canNotListen') }}
      </p>
      <p v-else-if="!recordingAvailable(data)" class="text-sm text-muted">
        {{ t('telephony.calls.noRecording') }}
      </p>
      <div v-else class="grid gap-(--liwan-gap-card)">
        <UButton v-if="!player" class="w-fit" :disabled="!hydrated || busy" :loading="busy" icon="i-lucide-play" @click="listen">
          {{ t('telephony.calls.listen') }}
        </UButton>
        <audio v-if="player" :src="player" controls class="w-full" @error="onAudioError" />
        <UAlert v-if="failed" role="alert" color="error" variant="subtle" :description="failed" data-testid="call-recording-error">
          <template #actions>
            <UButton size="xs" color="neutral" variant="outline" icon="i-lucide-refresh-cw" :disabled="!hydrated || busy" :loading="busy" :label="t('telephony.calls.retryRecording')" @click="listen" />
          </template>
        </UAlert>
      </div>
    </SharedRecordSection>
  </SharedRecordPage>
</template>
