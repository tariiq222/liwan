<script setup lang="ts">
import { hasFeature } from '@/modules/registry'
import { useQueryClient } from '@tanstack/vue-query'
import { TelephonyQueueDeleteSchema, type TelephonyQueueList } from '@liwan/contracts'
import TelephonyQueueForm from '@/components/telephony/TelephonyQueueForm.vue'
import { removeQueueFromList, TELEPHONY_QUEUES_KEY, useTelephonyQueuesQuery } from '@/composables/telephony/queuePresentation'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'
import { ApiError } from '@/composables/useApi'

/** Full edit page for one call queue: its configuration form and inline-confirmed deletion. */
const BACK_TO = '/settings/apps/telephony#queues'
const route = useRoute()
const { t } = useI18n()
const { $api } = useApi()
const { can } = useAccess()
const { me } = useMe()
const callbackAvailable = computed(() => hasFeature(me.value, 'telephony.ivr', true))
const hydrated = useHydrated()
const { locked: supportLocked, reason: supportReason } = useApprovalSettingsLock()
const toast = useToast()
const queryClient = useQueryClient()

const canManage = computed(() => can('telephony.manage'))
const id = computed(() => {
  const raw = typeof route.params.id === 'string' ? route.params.id : ''
  if (!/^\d+$/.test(raw)) return null
  const parsed = Number(raw)
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null
})

const query = useTelephonyQueuesQuery(computed(() => canManage.value && id.value !== null))
const queue = computed(() => query.data.value?.items.find(item => item.id === id.value) ?? null)
// Deleting a queue with its own recording rule drops that rule, which support may not change.
const deleteLocked = computed(() => supportLocked.value && queue.value !== null && queue.value.recording !== 'policy')
const loading = computed(() => id.value !== null && query.isPending.value)
const pageError = computed(() => {
  if (id.value === null) return new ApiError(404, 'not_found', t('errors.generic'))
  if (query.data.value) return queue.value ? null : new ApiError(404, 'not_found', t('errors.generic'))
  return query.error.value
})

const deleting = ref(false)
const confirmingDelete = ref(false)
const deleteError = ref<string | null>(null)

function retry() {
  if (!hydrated.value) return
  void query.refetch()
}

async function confirmDelete() {
  if (!hydrated.value || deleting.value || !queue.value || deleteLocked.value) return
  const targetId = queue.value.id
  deleting.value = true
  deleteError.value = null
  try {
    await $api(`/api/v1/telephony/queues/${targetId}`, { method: 'DELETE', schema: TelephonyQueueDeleteSchema })
    const cached = queryClient.getQueryData<TelephonyQueueList>(TELEPHONY_QUEUES_KEY)
    queryClient.setQueryData(TELEPHONY_QUEUES_KEY, removeQueueFromList(cached, targetId))
    await navigateTo(BACK_TO, { replace: true })
  } catch (error) {
    deleteError.value = error instanceof ApiError ? error.message : t('errors.generic')
    confirmingDelete.value = false
  } finally {
    deleting.value = false
  }
}

function onSaved() {
  toast.add({ title: t('telephony.queue.saved'), color: 'success' })
}
</script>

<template>
  <SharedSettingsPage>
    <SharedPageHeader
      :title="queue?.name ?? t('telephony.queue.editTitle')"
      :back-to="BACK_TO"
      :back-label="t('telephony.settings.queues')"
    />

    <SharedForbiddenState v-if="!canManage" :description="t('errors.forbidden')" />

    <SharedPageState v-else :loading="loading" :error="pageError" @retry="retry">
      <div v-if="queue" class="grid gap-(--liwan-gap-card)">
        <TelephonyQueueForm :callback-available="callbackAvailable" :key="queue.id" :queue="queue" :back-to="BACK_TO" @saved="onSaved" />

        <SharedRecordSection variant="panel" :title="t('telephony.queue.dangerTitle')" data-testid="telephony-queue-danger-card">
          <div class="grid gap-(--liwan-gap-card)">
            <UAlert v-if="deleteError" role="alert" color="error" variant="subtle" :description="deleteError" data-testid="telephony-queue-delete-error" />
            <div class="flex flex-wrap items-center justify-between gap-2">
              <p class="min-w-0 flex-1 text-sm text-muted">{{ deleteLocked ? supportReason : t('telephony.queue.deleteHint') }}</p>
              <UButton
                type="button"
                color="error"
                variant="outline"
                icon="i-lucide-trash-2"
                :disabled="!hydrated || deleting || confirmingDelete || deleteLocked"
                :label="t('telephony.queue.delete')"
                data-testid="telephony-queue-delete"
                @click="confirmingDelete = true"
              />
            </div>
            <SharedInlineConfirm
              v-if="confirmingDelete"
              :title="t('telephony.queue.deleteTitle', { name: queue.name })"
              :description="t('telephony.queue.deleteDescription')"
              :confirm-label="t('telephony.queue.delete')"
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
