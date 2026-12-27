<script setup lang="ts">
import { owningListBack } from '@/utils/recordListOrigin'
import { canReachPath } from '@/utils/accessPolicy'
import { ApiError } from '@/composables/useApi'
import { useHrLeaveFormat } from '@/composables/useHrLeaveFormat'
import { joinList } from '@/utils/listFormat'
import { useHrLeaveApproval, useHrLeaveRequest, useMyHrLeaveRequest, useLeaveDecision, useLeaveApprovalDecision, useCancellationDecision, useWithdrawLeaveRequest, type HrLeave, type HrLeaveDecision } from '@/composables/useHrLeave'
import type { LeaveConfirmKind } from '@/components/hr/LeaveDecisionConfirm.vue'
import { hrLeaveBadge } from '@/utils/hrLeaveBadge'
import { hrLeaveDecisionFeedback } from '@/utils/hrLeaveDecisionFeedback'
import { statusTag } from '@liwan/ui/app/utils/pageHeaderTag'

const props = defineProps<{ personal?: boolean }>()
const route = useRoute()
const { t } = useI18n()
const toast = useToast()
const { can } = useAccess()
const { me } = useMe()
const hydrated = useHydrated()
const { period, days } = useHrLeaveFormat()

const id = computed(() => Number(route.params.leaveId))
const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
const ownId = computed(() => props.personal && validId.value ? id.value : null)
const managementId = computed(() => !props.personal && validId.value ? id.value : null)
const ownQuery = useMyHrLeaveRequest(ownId)
const managementQuery = useHrLeaveRequest(managementId)
const query = computed(() => props.personal ? ownQuery : managementQuery)
const leave = computed(() => query.value.data.value)
const approvalQuery = useHrLeaveApproval(computed(() => leave.value ? id.value : null), () => !!props.personal)
// Invalid ids have no record to load and use the same not-found state as an unknown positive id.
const pageError = computed(() => query.value.error.value ?? (validId.value ? null : new ApiError(404, 'not_found', t('errors.generic'))))
// A reviewer who holds only hr.leave.read cannot open the administrative list, and the personal list follows the home
// company's capabilities, so the record returns to the nearest list its viewer may open, then to the self-service home.
const sourcePaths = computed(() => props.personal
  ? ['/account/leave']
  : [['/hr/leave', '/account/leave'].find(path => canReachPath(me.value, path)) ?? '/account'])
const backTo = computed(() => owningListBack(route.query, sourcePaths.value, route.hash))

// The stages of the workflow that decides this leave. The route answers 404 when no workflow governs it, and the section stays out.
const approval = computed(() => approvalQuery.data.value)
const approvalFailed = computed(() => approvalQuery.error.value instanceof ApiError && approvalQuery.error.value.status !== 404)
const APPROVAL_TONE = { approved: 'success', pending: 'info', rejected: 'destructive', waiting: 'neutral', cancel: 'neutral', skipped: 'neutral' } as const
const canReview = computed(() => !props.personal && approval.value?.can_review === true)

const headerTags = computed(() => leave.value
  ? [statusTag({ tone: hrLeaveBadge(leave.value.state).tone, label: t(hrLeaveBadge(leave.value.state).labelKey) }, 'hr-leave-state')]
  : [])

const decision = useLeaveDecision()
const approvalDecision = useLeaveApprovalDecision()
const cancellationDecision = useCancellationDecision()
const withdrawal = useWithdrawLeaveRequest()
const decisionError = ref('')
// Refuse, cancel and withdraw each ask inline first; only one confirmation is open at a time.
const confirming = ref<LeaveConfirmKind | null>(null)
const confirmationRevision = ref<number | null>(null)
// The state shown when the confirmation opened, so a refetch cannot move a refusal to a stage nobody reviewed.
const confirmationState = ref<HrLeave['state'] | null>(null)
function beginConfirm(kind: LeaveConfirmKind) {
  confirming.value = kind
  confirmationRevision.value = leave.value?.cancellation?.revision ?? null
  confirmationState.value = leave.value?.state ?? null
}
watch(id, () => { confirming.value = null; confirmationRevision.value = null; decisionError.value = '' })
const writing = computed(() => decision.isPending.value || approvalDecision.isPending.value || withdrawal.isPending.value || cancellationDecision.isPending.value)
const canApprove = computed(() => !props.personal && !!leave.value?.can_approve)
const canRefuse = computed(() => !props.personal && !!leave.value?.can_refuse)
const canCancel = computed(() => !!leave.value?.can_cancel)
const canRequestCancellation = computed(() => !!leave.value?.can_request_cancellation)
const canApproveCancellation = computed(() => !props.personal && !!leave.value?.can_approve_cancellation && can('hr.leave.approve'))
const canRefuseCancellation = computed(() => !props.personal && !!leave.value?.can_refuse_cancellation && can('hr.leave.approve'))
const cancelKind = computed(() => props.personal ? 'cancel' : 'managerCancel')

async function decide(kind: HrLeaveDecision, reason?: string) {
  if (!leave.value || !hydrated.value || writing.value) return
  decisionError.value = ''
  try {
    let feedbackKey: ReturnType<typeof hrLeaveDecisionFeedback> = null
    if (canReview.value && approval.value && (kind === 'approve' || kind === 'refuse')) {
      const updated = await approvalDecision.mutateAsync({ id: leave.value.id, action: kind === 'approve' ? 'approve' : 'reject', revision: approval.value.revision, comment: reason })
      feedbackKey = hrLeaveDecisionFeedback(updated.state)
    } else {
      // Approve acts on the record as shown now; the others act on what their confirmation opened with.
      const state = kind === 'approve' ? leave.value.state : confirmationState.value ?? leave.value.state
      const updated = await decision.mutateAsync({ id: leave.value.id, decision: kind, state, reason, mine: !!props.personal })
      if (kind === 'approve' || kind === 'refuse') feedbackKey = hrLeaveDecisionFeedback(updated.state)
    }
    confirming.value = null
    if (feedbackKey) toast.add({ title: t(feedbackKey), color: 'success' })
  } catch (cause) {
    decisionError.value = cause instanceof ApiError && cause.status === 409 && !canReview.value
      ? t('hr.leave.cancellationConflict')
      : cause instanceof ApiError ? cause.message : t('errors.generic')
    if (cause instanceof ApiError && (cause.status === 409 || cause.status === 403)) {
      await Promise.all([query.value.refetch(), approvalQuery.refetch()])
      // A reviewer who may still review keeps the open confirmation and the comment typed in it.
      if (cause.status === 403 || !canReview.value) confirming.value = null
    }
  }
}

async function onConfirm(reason: string) {
  if (confirming.value === 'withdraw') return withdraw()
  if (confirming.value === 'approveCancellation' || confirming.value === 'refuseCancellation') {
    if (!leave.value?.cancellation || !confirmationRevision.value || !hydrated.value || writing.value || (confirming.value === 'refuseCancellation' && !reason.trim())) return
    decisionError.value = ''
    try {
      await cancellationDecision.mutateAsync({ id: leave.value.id, revision: confirmationRevision.value, decision: confirming.value === 'approveCancellation' ? 'approve' : 'refuse', reason })
      confirming.value = null
    } catch (cause) {
      decisionError.value = cause instanceof ApiError && cause.status === 409 ? t('hr.leave.cancellationConflict') : cause instanceof ApiError ? cause.message : t('errors.generic')
      if (cause instanceof ApiError && cause.status === 409) { confirming.value = null; await query.value.refetch() }
    }
    return
  }
  if (confirming.value) return decide(confirming.value === 'requestCancellation' || confirming.value === 'managerCancel' ? 'cancel' : confirming.value, reason)
}

/** A withdrawn request is deleted, so the record is left for the list it came from. */
async function withdraw() {
  if (!leave.value || !hydrated.value || writing.value) return
  decisionError.value = ''
  try {
    await withdrawal.mutateAsync({ id: leave.value.id, mine: !!props.personal })
    await navigateTo(backTo.value, { replace: true })
  } catch (cause) {
    decisionError.value = cause instanceof ApiError && cause.status === 409 ? t('hr.leave.cancellationConflict') : cause instanceof ApiError ? cause.message : t('errors.generic')
    if (cause instanceof ApiError && cause.status === 409) await query.value.refetch()
  }
}
</script>

<template>
  <SharedRecordPage
    :keep-content="!!leave"
    :title="leave?.leave_type.name || t('hr.leave.record')"
    :tags="headerTags"
    :back-to="backTo"
    :loading="query.isLoading.value"
    :error="pageError"
    @retry="query.refetch"
  >
    <template v-if="leave && (canReview || canApprove || canRefuse || leave.can_withdraw || canCancel || canRequestCancellation || canApproveCancellation || canRefuseCancellation)" #actions>
      <UButton v-if="canApprove || canReview" color="primary" icon="i-lucide-check" :loading="decision.isPending.value" :disabled="!hydrated || writing" :label="t('hr.leave.approve')" data-testid="hr-leave-record-approve" @click="decide('approve')" />
      <UButton v-if="canRefuse || canReview" color="neutral" variant="outline" icon="i-lucide-x" :disabled="!hydrated || decision.isPending.value" :label="t('hr.leave.refuse')" data-testid="hr-leave-record-refuse" @click="beginConfirm('refuse')" />
      <UButton v-if="leave.can_withdraw" color="error" variant="outline" icon="i-lucide-undo-2" :disabled="!hydrated || writing" :label="t('hr.leave.withdraw')" data-testid="hr-leave-record-withdraw" @click="beginConfirm('withdraw')" />
      <UButton v-if="canCancel" color="error" variant="outline" icon="i-lucide-ban" :disabled="!hydrated || writing" :label="t(`hr.leave.${cancelKind}`)" data-testid="hr-leave-record-cancel" @click="beginConfirm(cancelKind)" />
      <UButton v-if="canRequestCancellation" color="neutral" variant="outline" icon="i-lucide-calendar-x" :disabled="!hydrated || writing" :label="t('hr.leave.requestCancellation')" data-testid="hr-leave-record-request-cancellation" @click="beginConfirm('requestCancellation')" />
      <UButton v-if="canApproveCancellation" color="primary" :disabled="!hydrated || writing" :label="t('hr.leave.approveCancellation')" data-testid="hr-leave-record-approve-cancellation" @click="beginConfirm('approveCancellation')" />
      <UButton v-if="canRefuseCancellation" color="neutral" variant="outline" :disabled="!hydrated || writing" :label="t('hr.leave.refuseCancellation')" data-testid="hr-leave-record-refuse-cancellation" @click="beginConfirm('refuseCancellation')" />
    </template>
    <UAlert v-if="decisionError" role="alert" color="error" variant="subtle" :title="decisionError" data-testid="hr-leave-decision-error" />
    <HrLeaveDecisionConfirm
      v-if="leave && confirming"
      :kind="confirming"
      :leave="leave"
      :pending="writing"
      @confirm="onConfirm($event)"
      @cancel="confirming = null"
    />
    <template v-if="leave">
      <SharedRecordSection v-if="leave.cancellation" :title="t('hr.leave.cancellationTitle')">
        <SharedStatusBadge :tone="leave.cancellation.state === 'refused' ? 'destructive' : leave.cancellation.state === 'pending' ? 'warning' : 'success'" :label="t(`hr.leave.cancellationStates.${leave.cancellation.state}`)" />
        <p class="mt-2 text-sm">{{ t('hr.leave.cancellationInitiator', { name: leave.cancellation.initiator.name }) }}</p>
        <p v-if="leave.cancellation.reason" class="whitespace-pre-line text-sm">{{ leave.cancellation.reason }}</p>
        <p v-if="leave.cancellation.reviewer" class="mt-2 text-sm">{{ t('hr.leave.cancellationReviewer', { name: leave.cancellation.reviewer.name }) }}</p>
        <p v-if="leave.cancellation.review_reason" class="whitespace-pre-line text-sm">{{ leave.cancellation.review_reason }}</p>
      </SharedRecordSection>
      <SharedIdentityCard :id="leave.id" :name="leave.leave_type.name" :subtitle="leave.employee.name" />
      <SharedRecordSection v-if="approval || approvalFailed" :title="t('hr.leave.approval.title')" data-testid="hr-leave-approval">
        <UAlert v-if="approvalFailed" role="alert" color="error" variant="subtle" :title="t('hr.leave.approval.loadError')" />
        <template v-if="approval">
          <ol class="space-y-3">
            <SharedSubCard v-for="step in approval.steps" :key="step.sequence" as="li" class="flex flex-wrap items-center justify-between gap-3">
              <div class="min-w-0 flex-1">
                <h3 class="text-sm font-semibold text-highlighted">{{ step.sequence }}. {{ step.name }}</h3>
                <p class="mt-1 flex min-w-0 items-center gap-2 text-sm text-muted"><SharedPersonAvatar :people="step.reviewers" /><span class="min-w-0 truncate">{{ joinList(step.reviewers.map(person => person.name), t) }}</span></p>
              </div>
              <SharedStatusBadge :tone="APPROVAL_TONE[step.status]" :label="t(`hr.leave.approval.status.${step.status}`)" />
            </SharedSubCard>
          </ol>
        </template>
      </SharedRecordSection>
      <SharedRecordSection v-if="leave.notes" :title="t('hr.leave.form.notes')">
        <p class="whitespace-pre-line text-sm">{{ leave.notes }}</p>
      </SharedRecordSection>
    </template>
    <template v-if="leave" #aside>
      <SharedPropertiesPanel>
        <SharedPropertyRow :label="t('hr.leave.columns.employee')" :value="leave.employee.name" />
        <SharedPropertyRow :label="t('hr.leave.columns.type')" :value="leave.leave_type.name" />
        <SharedPropertyRow :label="t('hr.leave.columns.period')"><bdi>{{ period(leave) }}</bdi></SharedPropertyRow>
        <SharedPropertyRow :label="t('hr.leave.columns.days')" :value="days(leave.number_of_days)" />
        <SharedPropertyRow :label="t('hr.leave.columns.state')" :value="t(hrLeaveBadge(leave.state).labelKey)" />
      </SharedPropertiesPanel>
    </template>
  </SharedRecordPage>
</template>
