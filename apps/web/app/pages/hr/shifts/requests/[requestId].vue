<script setup lang="ts">
import { owningListBack } from '@/utils/recordListOrigin'
import { hrShiftRequestTone } from '@/utils/hrShiftRequestTone'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { ApiError } from '@/composables/useApi'
import { useHrShiftRequest } from '@/composables/useHrShiftRequests'
import ShiftRequestDecision from '@/components/hr/shifts/ShiftRequestDecision.vue'

// One shift change request: what is asked, and the shift manager's decision while it waits.
const route = useRoute()
const { t } = useI18n()

const id = computed(() => Number(route.params.requestId))
const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
const query = useHrShiftRequest(computed(() => validId.value ? id.value : null))
const request = computed(() => query.data.value ?? null)
const pageError = computed(() => query.error.value ?? (validId.value ? null : new ApiError(404, 'not_found', t('errors.generic'))))
const sourcePaths = useRecordListPaths(['/hr/shifts/requests'])
const backTo = computed(() => owningListBack(route.query, sourcePaths.value, route.hash))
const period = useHrShiftPeriod()
</script>

<template>
  <SharedRecordPage
    :title="request?.employee.name || t('hrShifts.requests.title')"
    :back-to="backTo"
    :back-label="t('hrShifts.requests.title')"
    :loading="query.isLoading.value"
    :error="pageError"
    :keep-content="!!request"
    @retry="query.refetch"
  >
    <template v-if="request">
      <SharedIdentityCard :id="request.employee.id" :name="request.employee.name" :subtitle="period(request)">
        <template #badge>
          <SharedStatusBadge size="sm" :tone="hrShiftRequestTone(request.state)" :label="t(`hrShifts.requests.state.${request.state}`)" />
        </template>
      </SharedIdentityCard>

      <SharedRecordSection variant="panel" :title="t('hrShifts.requests.note')">
        <p class="whitespace-pre-line text-sm">{{ request.note }}</p>
      </SharedRecordSection>

      <SharedRecordSection v-if="request.rejection_reason" variant="panel" :title="t('hrShifts.requests.reason')">
        <p class="whitespace-pre-line text-sm">{{ request.rejection_reason }}</p>
      </SharedRecordSection>

      <ShiftRequestDecision :key="request.id" :request="request" @stale="query.refetch" />
    </template>

    <template v-if="request" #aside>
      <SharedPropertiesPanel>
        <SharedPropertyRow :label="t('hrShifts.requests.employee')" :value="request.employee.name" />
        <SharedPropertyRow :label="t('hrShifts.requests.requestedBy')" :value="request.requested_by.name" />
        <SharedPropertyRow :label="t('hrShifts.requests.period')" :value="period(request)" />
        <SharedPropertyRow v-if="request.decided_by" :label="t('hrShifts.requests.decidedBy')" :value="request.decided_by.name" />
        <SharedPropertyRow v-if="request.decided_at" :label="t('hrShifts.requests.decidedAt')" :value="formatDateTime(request.decided_at)" />
        <SharedPropertyRow v-if="request.assignment_id" :label="t('hrShifts.requests.appliedSchedule')">
          <NuxtLink :to="`/hr/shifts/assignments/${request.assignment_id}`" class="text-primary hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary">{{ t('hrShifts.requests.openAssignment') }}</NuxtLink>
        </SharedPropertyRow>
      </SharedPropertiesPanel>
    </template>
  </SharedRecordPage>
</template>
