<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  TelephonyLineListSchema,
  TelephonyLineSchema,
  type TelephonyLine,
  type TelephonyLineList,
} from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import {
  LINE_KIND_LABEL_KEY,
  LINE_STATE_TONE,
  TELEPHONY_LINES_KEY,
  upsertLineInList,
} from '@/composables/telephony/linePresentation'
import { useTelephonyProvisioning } from '@/composables/telephony/useTelephonyProvisioning'
import TelephonyProvisioningBanner from './TelephonyProvisioningBanner.vue'

/*
 * The lines card of the telephony settings (DESIGN.md §6): lists the company's SIP trunks and FXO/GSM gateways,
 * their live connection status, default outbound marker, assigned DIDs with where each one routes, and live test/edit
 * actions. Adding a line opens the route-backed create panel at `/settings/apps/telephony/lines/new`; editing opens
 * the full edit page at `/settings/apps/telephony/lines/<id>/edit`.
 */
const props = defineProps<{ id: string; canEdit: boolean }>()
const { t } = useI18n()
const { $api } = useApi()
const hydrated = useHydrated()
const queryClient = useQueryClient()
const { provisioning, clearProvisioning } = useTelephonyProvisioning()

const lines = useQuery({
  queryKey: TELEPHONY_LINES_KEY,
  queryFn: ({ signal }) => $api('/api/v1/telephony/lines', { schema: TelephonyLineListSchema, signal }),
})
const rows = computed(() => lines.data.value?.items ?? [])
const activeProvisioning = computed(() => {
  const notice = provisioning.value
  if (!notice) return null
  return rows.value.some(row => row.id === notice.lineId) ? notice : null
})

const testingId = ref<number | null>(null)
const testError = ref<string | null>(null)

async function testLine(line: TelephonyLine) {
  if (!hydrated.value || !props.canEdit || testingId.value !== null) return
  testingId.value = line.id
  testError.value = null
  try {
    const tested = await $api(`/api/v1/telephony/lines/${line.id}/test`, {
      method: 'POST',
      schema: TelephonyLineSchema,
    })
    const current = lines.data.value as TelephonyLineList | undefined
    queryClient.setQueryData(TELEPHONY_LINES_KEY, upsertLineInList(current, tested))
  } catch (error) {
    testError.value = error instanceof ApiError ? error.message : t('errors.generic')
  } finally {
    testingId.value = null
  }
}
</script>

<template>
  <SharedRecordSection
    :id="id"
    variant="panel"
    class="liwan-settings-anchor"
    :title="t('telephony.settings.lines')"
    :description="t('telephony.settings.linesHint')"
    data-testid="telephony-lines-card"
  >
    <template #actions>
      <UButton
        v-if="canEdit"
        to="/settings/apps/telephony/lines/new"
        icon="i-lucide-plus"
        :disabled="!hydrated"
        :label="t('telephony.settings.lineAdd')"
        data-testid="telephony-line-add"
      />
    </template>

    <SharedPageState
      :loading="lines.isLoading.value"
      :error="lines.data.value ? null : lines.error.value"
      @retry="lines.refetch"
    >
      <div class="grid gap-(--liwan-gap-card)">
        <TelephonyProvisioningBanner
          v-if="activeProvisioning"
          :notice="activeProvisioning"
          @dismiss="clearProvisioning"
        />

        <UAlert
          v-if="testError"
          role="alert"
          color="error"
          variant="subtle"
          :description="testError"
          data-testid="telephony-line-test-error"
        />

        <ul v-if="rows.length" class="grid gap-(--liwan-gap-card)" data-testid="telephony-lines">
          <SharedSubCard
            v-for="line in rows"
            :key="line.id"
            as="li"
            :data-testid="`telephony-line-${line.id}`"
          >
            <div class="grid gap-2">
              <div class="flex flex-wrap items-start justify-between gap-2">
                <div class="min-w-0 flex-1 grid gap-1">
                  <div class="flex flex-wrap items-center gap-2">
                    <span class="text-sm font-semibold text-highlighted">{{ line.name }}</span>
                    <SharedStatusBadge
                      :tone="LINE_STATE_TONE[line.state]"
                      :label="t(`telephony.settings.lineState.${line.state}`)"
                      :data-testid="`telephony-line-state-${line.id}`"
                    />
                    <UBadge
                      v-if="line.isDefaultOutbound"
                      color="primary"
                      variant="subtle"
                      size="sm"
                      :data-testid="`telephony-line-default-${line.id}`"
                    >
                      {{ t('telephony.settings.lineDefaultOutbound') }}
                    </UBadge>
                  </div>

                  <p class="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted">
                    <span>{{ t(LINE_KIND_LABEL_KEY[line.kind]) }}</span>
                    <template v-if="line.mode === 'a' && line.providerHost">
                      <span aria-hidden="true">·</span>
                      <bdi dir="ltr" class="tabular-nums">{{ line.providerHost }}:{{ line.providerPort }}</bdi>
                    </template>
                    <template v-else-if="line.mode === 'b' && line.authUsername">
                      <span aria-hidden="true">·</span>
                      <bdi dir="ltr" class="font-mono">{{ line.authUsername }}</bdi>
                    </template>
                  </p>

                  <p
                    v-if="line.stateDetail"
                    class="text-xs"
                    :class="line.state === 'failed' ? 'text-status-danger-foreground' : 'text-muted'"
                    :data-testid="`telephony-line-detail-${line.id}`"
                  >
                    <bdi dir="auto">{{ line.stateDetail }}</bdi>
                  </p>
                </div>

                <div v-if="canEdit" class="flex shrink-0 flex-wrap items-center gap-2">
                  <UButton
                    type="button"
                    size="sm"
                    color="neutral"
                    variant="outline"
                    icon="i-lucide-plug-zap"
                    :disabled="!hydrated || testingId !== null"
                    :loading="testingId === line.id"
                    :label="t('telephony.settings.lineTest')"
                    :data-testid="`telephony-line-test-${line.id}`"
                    @click="testLine(line)"
                  />
                  <UButton
                    size="sm"
                    color="neutral"
                    variant="outline"
                    icon="i-lucide-pencil"
                    :to="`/settings/apps/telephony/lines/${line.id}/edit`"
                    :disabled="!hydrated"
                    :label="t('app.edit')"
                    :data-testid="`telephony-line-edit-${line.id}`"
                  />
                </div>
              </div>

              <ul
                v-if="line.numbers.length"
                class="flex flex-wrap gap-2 border-t border-default pt-2"
                :data-testid="`telephony-line-numbers-${line.id}`"
              >
                <li
                  v-for="entry in line.numbers"
                  :key="entry.number"
                  class="flex items-center gap-1.5 rounded-inner bg-muted/60 px-2 py-1 text-xs"
                >
                  <bdi dir="ltr" class="font-medium tabular-nums text-highlighted">{{ entry.number }}</bdi>
                  <UIcon name="i-lucide-arrow-right" class="size-3 text-muted rtl:rotate-180" aria-hidden="true" />
                  <span v-if="entry.destination?.extension" class="text-toned">
                    <bdi dir="ltr" class="tabular-nums">{{ entry.destination.extension.number }}</bdi>
                    <template v-if="entry.destination.extension.userName"> · {{ entry.destination.extension.userName }}</template>
                  </span>
                  <span v-else-if="entry.destination?.queue" class="text-toned">
                    {{ t('telephony.destination.queueNamed', { name: entry.destination.queue.name }) }}
                  </span>
                  <span v-else class="text-muted">{{ t('telephony.settings.lineNumberUnrouted') }}</span>
                </li>
              </ul>
            </div>
          </SharedSubCard>
        </ul>

        <SharedEmptyState
          v-else
          icon="i-lucide-cable"
          :title="t('telephony.settings.linesEmpty')"
          :description="t('telephony.settings.linesEmptyHint')"
          data-testid="telephony-lines-empty"
        >
          <template v-if="canEdit" #action>
            <UButton
              to="/settings/apps/telephony/lines/new"
              icon="i-lucide-plus"
              :disabled="!hydrated"
              :label="t('telephony.settings.lineAdd')"
              data-testid="telephony-line-add-empty"
            />
          </template>
        </SharedEmptyState>
      </div>
    </SharedPageState>
  </SharedRecordSection>
</template>
