<script setup lang="ts">
import { useQueryClient } from '@tanstack/vue-query'
import { TelephonyReportScheduleDeleteSchema } from '@liwan/contracts'
import TelephonyReportScheduleForm from '@/components/telephony/TelephonyReportScheduleForm.vue'
import { useReportScheduleAccess, useReportSchedules } from '@/composables/telephony/useReportSchedules'
import { ApiError } from '@/composables/useApi'
const { t } = useI18n()
const { $api } = useApi()
const route = useRoute()
const hydrated = useHydrated()
const client = useQueryClient()
const toast = useToast()
const allowed = useReportScheduleAccess()
const router = useRouter()
const backTo = computed(() => router.resolve({ path: '/calls/reports', query: route.query, hash: '#schedules' }).href)
const id = computed(() => typeof route.params.id === 'string' && /^\d+$/.test(route.params.id) && Number.isSafeInteger(Number(route.params.id)) && Number(route.params.id) > 0 ? Number(route.params.id) : null)
const query = useReportSchedules(computed(() => allowed.value && id.value !== null))
const schedule = computed(() => query.data.value?.items.find(item => item.id === id.value))
const error = computed(() => id.value === null || (query.data.value && !schedule.value) ? new ApiError(404, 'not_found', t('errors.generic')) : query.error.value)
const confirming = ref(false)
const deleting = ref(false)
const deleteError = ref<string | null>(null)
async function remove() {
  if (!hydrated.value || deleting.value || !schedule.value || !allowed.value) return
  deleting.value = true
  deleteError.value = null
  try {
    await $api(`/api/v1/telephony/report-schedules/${schedule.value.id}`, { method: 'DELETE', schema: TelephonyReportScheduleDeleteSchema })
    await client.invalidateQueries({ queryKey: ['telephony', 'report-schedules'] })
    await navigateTo(backTo.value, { replace: true })
  } catch (error) { deleteError.value = error instanceof ApiError ? error.message : t('errors.generic') }
  finally { deleting.value = false }
}
</script>

<template>
  <SharedSettingsPage>
    <SharedPageHeader :title="schedule?.name ?? t('telephony.schedules.edit')" :back-to="backTo" :back-label="t('telephony.reports.title')" />
    <SharedForbiddenState v-if="!allowed" :description="t('telephony.reports.forbidden')" />
    <SharedPageState v-else :loading="id !== null && query.isLoading.value" :error="error" @retry="query.refetch()">
      <div v-if="schedule" class="grid gap-(--liwan-gap-card)">
        <TelephonyReportScheduleForm :key="schedule.id" :schedule="schedule" :back-to="backTo" @saved="toast.add({ title: t('telephony.schedules.saved'), color: 'success' })" />
        <SharedRecordSection variant="panel" :title="t('telephony.schedules.delete')">
          <div class="grid gap-(--liwan-gap-card)">
            <UAlert v-if="deleteError" color="error" variant="subtle" :description="deleteError" />
            <div class="flex flex-wrap items-center justify-between gap-2">
              <p class="text-sm text-muted">{{ t('telephony.schedules.deleteHint') }}</p>
              <UButton color="error" variant="outline" icon="i-lucide-trash-2" :disabled="!hydrated || deleting || confirming" :label="t('telephony.schedules.delete')" @click="confirming = true" />
            </div>
            <SharedInlineConfirm v-if="confirming" :title="t('telephony.schedules.delete')" :description="t('telephony.schedules.deleteHint')" :confirm-label="t('telephony.schedules.delete')" :pending="deleting" @confirm="remove" @cancel="confirming = false" />
          </div>
        </SharedRecordSection>
      </div>
    </SharedPageState>
  </SharedSettingsPage>
</template>
