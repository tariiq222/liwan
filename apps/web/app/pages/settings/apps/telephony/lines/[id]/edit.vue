<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  TelephonyLineDeleteSchema,
  TelephonyLineListSchema,
  TelephonyLineSchema,
  TelephonyLineWriteSchema,
  type TelephonyLineList,
} from '@liwan/contracts'
import { statusTag, type PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import { callTime } from '@/components/telephony/callPresentation'
import TelephonyLineForm from '@/components/telephony/TelephonyLineForm.vue'
import TelephonyProvisioningBanner from '@/components/telephony/TelephonyProvisioningBanner.vue'
import {
  LINE_KIND_LABEL_KEY,
  LINE_STATE_TONE,
  removeLineFromList,
  stripLineProvisioning,
  TELEPHONY_LINES_KEY,
  upsertLineInList,
} from '@/composables/telephony/linePresentation'
import { useTelephonyProvisioning } from '@/composables/telephony/useTelephonyProvisioning'
import { ApiError } from '@/composables/useApi'

/**
 * Full edit page for a single telephony line: live status and operational actions (live test, default outbound
 * selection, mode `b` credential rotation), the line configuration form, and inline-confirmed deletion.
 */
const BACK_TO = '/settings/apps/telephony#lines'
const route = useRoute()
const { t } = useI18n()
const { $api } = useApi()
const { me } = useMe()
const { can } = useAccess()
const hydrated = useHydrated()
const toast = useToast()
const queryClient = useQueryClient()
const { provisioning, setProvisioning, clearProvisioning } = useTelephonyProvisioning()

const canManage = computed(() => can('telephony.manage'))
const id = computed(() => {
  const raw = typeof route.params.id === 'string' ? route.params.id : ''
  if (!/^\d+$/.test(raw)) return null
  const parsed = Number(raw)
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null
})

const query = useQuery({
  queryKey: TELEPHONY_LINES_KEY,
  enabled: computed(() => canManage.value && id.value !== null),
  queryFn: ({ signal }) => $api('/api/v1/telephony/lines', { schema: TelephonyLineListSchema, signal }),
})

const line = computed(() => (id.value === null ? null : query.data.value?.items.find(item => item.id === id.value) ?? null))
const loading = computed(() => id.value !== null && query.isPending.value)
const pageError = computed(() => {
  if (id.value === null) return new ApiError(404, 'not_found', t('errors.generic'))
  if (query.error.value) return query.error.value
  if (!query.isPending.value && query.data.value && !line.value) return new ApiError(404, 'not_found', t('errors.generic'))
  return null
})

const lineProvisioning = computed(() => (
  provisioning.value && line.value && provisioning.value.lineId === line.value.id ? provisioning.value : null
))

const headerTags = computed<PageHeaderTag[]>(() => {
  if (!line.value) return []
  const items: PageHeaderTag[] = [
    { label: t(LINE_KIND_LABEL_KEY[line.value.kind]), kind: 'category' },
    statusTag(
      { tone: LINE_STATE_TONE[line.value.state], label: t(`telephony.settings.lineState.${line.value.state}`) },
      'telephony-line-edit-state',
    ),
  ]
  if (line.value.isDefaultOutbound) {
    items.push({ label: t('telephony.settings.lineDefaultOutbound'), tone: 'primary', testId: 'telephony-line-edit-default' })
  }
  return items
})

const lastTestedLabel = computed(() => (
  line.value?.lastTestedAt ? callTime(line.value.lastTestedAt, me.value?.tz) : null
))

const testing = ref(false)
const settingDefault = ref(false)
const rotating = ref(false)
const deleting = ref(false)
const confirmingDelete = ref(false)
const actionError = ref<string | null>(null)
const busy = computed(() => !hydrated.value || testing.value || settingDefault.value || rotating.value || deleting.value)

function retry() {
  if (!hydrated.value) return
  void query.refetch()
}

async function runTest() {
  if (busy.value || !line.value) return
  testing.value = true
  actionError.value = null
  try {
    const tested = await $api(`/api/v1/telephony/lines/${line.value.id}/test`, {
      method: 'POST',
      schema: TelephonyLineSchema,
    })
    const cached = queryClient.getQueryData<TelephonyLineList>(TELEPHONY_LINES_KEY)
    queryClient.setQueryData(TELEPHONY_LINES_KEY, upsertLineInList(cached, tested))
    toast.add({
      title: tested.state === 'connected' ? t('telephony.settings.lineTestSuccess') : t('telephony.settings.lineTestFinished'),
      description: tested.stateDetail ?? undefined,
      color: tested.state === 'connected' ? 'success' : 'warning',
    })
  } catch (error) {
    actionError.value = error instanceof ApiError ? error.message : t('errors.generic')
  } finally {
    testing.value = false
  }
}

async function setDefaultOutbound() {
  if (busy.value || !line.value) return
  settingDefault.value = true
  actionError.value = null
  try {
    const written = await $api(`/api/v1/telephony/lines/${line.value.id}`, {
      method: 'PATCH',
      body: { isDefaultOutbound: true },
      schema: TelephonyLineWriteSchema,
    })
    const cached = queryClient.getQueryData<TelephonyLineList>(TELEPHONY_LINES_KEY)
    queryClient.setQueryData(TELEPHONY_LINES_KEY, upsertLineInList(cached, stripLineProvisioning(written)))
    toast.add({ title: t('telephony.settings.lineDefaultUpdated'), color: 'success' })
  } catch (error) {
    actionError.value = error instanceof ApiError ? error.message : t('errors.generic')
  } finally {
    settingDefault.value = false
  }
}

async function rotateCredentials() {
  if (busy.value || !line.value || line.value.mode !== 'b') return
  rotating.value = true
  actionError.value = null
  try {
    const written = await $api(`/api/v1/telephony/lines/${line.value.id}/rotate-credentials`, {
      method: 'POST',
      schema: TelephonyLineWriteSchema,
    })
    const cached = queryClient.getQueryData<TelephonyLineList>(TELEPHONY_LINES_KEY)
    queryClient.setQueryData(TELEPHONY_LINES_KEY, upsertLineInList(cached, stripLineProvisioning(written)))
    if (written.provisioning && me.value) {
      setProvisioning({
        userId: me.value.id,
        companyId: me.value.company.id,
        lineId: written.id,
        lineName: written.name,
        provisioning: written.provisioning,
      })
    }
    toast.add({ title: t('telephony.settings.lineRotatedSuccess'), color: 'success' })
  } catch (error) {
    actionError.value = error instanceof ApiError ? error.message : t('errors.generic')
  } finally {
    rotating.value = false
  }
}

async function confirmDelete() {
  if (busy.value || !line.value) return
  const targetId = line.value.id
  deleting.value = true
  actionError.value = null
  try {
    await $api(`/api/v1/telephony/lines/${targetId}`, {
      method: 'DELETE',
      schema: TelephonyLineDeleteSchema,
    })
    const cached = queryClient.getQueryData<TelephonyLineList>(TELEPHONY_LINES_KEY)
    queryClient.setQueryData(TELEPHONY_LINES_KEY, removeLineFromList(cached, targetId))
    if (provisioning.value?.lineId === targetId) clearProvisioning()
    await navigateTo(BACK_TO, { replace: true })
  } catch (error) {
    actionError.value = error instanceof ApiError ? error.message : t('errors.generic')
    confirmingDelete.value = false
  } finally {
    deleting.value = false
  }
}

function onSaved() {
  toast.add({ title: t('telephony.settings.lineSaved'), color: 'success' })
}
</script>

<template>
  <SharedSettingsPage>
    <SharedPageHeader
      :title="line?.name ?? t('telephony.settings.lineEditTitle')"
      :tags="headerTags"
      :back-to="BACK_TO"
      :back-label="t('telephony.settings.lines')"
    />

    <SharedForbiddenState v-if="!canManage" :description="t('errors.forbidden')" />

    <SharedPageState v-else :loading="loading" :error="pageError" @retry="retry">
      <div v-if="line" class="grid gap-(--liwan-gap-card)">
        <TelephonyProvisioningBanner
          v-if="lineProvisioning"
          :notice="lineProvisioning"
          @dismiss="clearProvisioning"
        />

        <SharedRecordSection
          variant="panel"
          :title="t('telephony.settings.lineStatusTitle')"
          data-testid="telephony-line-status-card"
        >
          <div class="grid gap-(--liwan-gap-card)">
            <UAlert
              v-if="actionError"
              role="alert"
              color="error"
              variant="subtle"
              :description="actionError"
              data-testid="telephony-line-action-error"
            />

            <dl class="liwan-auto-grid">
              <div>
                <dt class="text-xs text-muted">{{ t('telephony.settings.lineStatusLabel') }}</dt>
                <dd class="mt-1 flex flex-wrap items-center gap-2">
                  <SharedStatusBadge
                    :tone="LINE_STATE_TONE[line.state]"
                    :label="t(`telephony.settings.lineState.${line.state}`)"
                    data-testid="telephony-line-status-badge"
                  />
                  <UBadge v-if="line.isDefaultOutbound" color="primary" variant="subtle" size="sm">
                    {{ t('telephony.settings.lineDefaultOutbound') }}
                  </UBadge>
                </dd>
              </div>

              <div>
                <dt class="text-xs text-muted">{{ t('telephony.settings.lineLastTested') }}</dt>
                <dd class="mt-1 text-sm text-highlighted">
                  <bdi v-if="lastTestedLabel" dir="ltr" class="tabular-nums">{{ lastTestedLabel }}</bdi>
                  <span v-else class="text-muted">{{ t('telephony.settings.lineNeverTested') }}</span>
                </dd>
              </div>
            </dl>

            <p
              v-if="line.stateDetail"
              class="text-sm"
              :class="line.state === 'failed' ? 'text-status-danger-foreground' : 'text-muted'"
              data-testid="telephony-line-status-detail"
            >
              <bdi dir="auto">{{ line.stateDetail }}</bdi>
            </p>

            <div class="flex flex-wrap items-center gap-2">
              <UButton
                type="button"
                color="neutral"
                variant="outline"
                icon="i-lucide-plug-zap"
                :loading="testing"
                :disabled="busy"
                :label="t('telephony.settings.lineTest')"
                data-testid="telephony-line-edit-test"
                @click="runTest"
              />

              <UButton
                v-if="line.state === 'connected' && !line.isDefaultOutbound"
                type="button"
                color="neutral"
                variant="outline"
                icon="i-lucide-star"
                :loading="settingDefault"
                :disabled="busy"
                :label="t('telephony.settings.lineSetDefaultOutbound')"
                data-testid="telephony-line-set-default"
                @click="setDefaultOutbound"
              />

              <UButton
                v-if="line.mode === 'b'"
                type="button"
                color="neutral"
                variant="outline"
                icon="i-lucide-key-round"
                :loading="rotating"
                :disabled="busy"
                :label="t('telephony.settings.lineRotateCredentials')"
                data-testid="telephony-line-rotate"
                @click="rotateCredentials"
              />
            </div>
          </div>
        </SharedRecordSection>

        <TelephonyLineForm :key="line.id" :line="line" :back-to="BACK_TO" @saved="onSaved" />

        <SharedRecordSection
          variant="panel"
          :title="t('telephony.settings.lineDangerTitle')"
          data-testid="telephony-line-danger-card"
        >
          <div class="grid gap-(--liwan-gap-card)">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <p class="min-w-0 flex-1 text-sm text-muted">
                {{ t('telephony.settings.lineDeleteHint') }}
              </p>
              <UButton
                type="button"
                color="error"
                variant="outline"
                icon="i-lucide-trash-2"
                :disabled="busy || confirmingDelete"
                :label="t('telephony.settings.lineDelete')"
                data-testid="telephony-line-delete"
                @click="confirmingDelete = true"
              />
            </div>

            <SharedInlineConfirm
              v-if="confirmingDelete"
              :title="t('telephony.settings.lineDeleteTitle', { name: line.name })"
              :description="t('telephony.settings.lineDeleteDescription')"
              :confirm-label="t('telephony.settings.lineDelete')"
              :pending="deleting"
              @confirm="confirmDelete"
              @cancel="confirmingDelete = false"
            />
          </div>
        </SharedRecordSection>
      </div>
    </SharedPageState>
  </SharedSettingsPage>
</template>
