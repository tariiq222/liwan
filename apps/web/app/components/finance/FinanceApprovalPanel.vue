<script setup lang="ts">
import type { FinanceApprovalDetail } from '@liwan/contracts'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { ApiError } from '@/composables/useApi'
import { useFinanceDocumentApprovalAction, type FinanceApprovalFamily } from '@/composables/finance/useFinanceApprovals'
import { joinList } from '@/utils/listFormat'
import { FINANCE_APPROVAL_STATUS_TONE, FINANCE_APPROVAL_STEP_TONE, financeApprovalErrorKey } from './approvalErrors'
import { readFinanceActions } from './financeActions'
import { financeErrorMessage } from './financeErrors'
import FinanceBlockedNotice from './FinanceBlockedNotice.vue'

// Reusable approval status, review stages, history timeline and inline decision controls for Finance documents
// (invoices, bills, credit/debit notes, manual journal entries and payments).
const props = defineProps<{
  family: FinanceApprovalFamily
  recordId: number
  approval: FinanceApprovalDetail
  disabled?: boolean
}>()

const emit = defineEmits<{ conflict: [] }>()

const { t, te } = useI18n()
const hydrated = useHydrated()
const action = useFinanceDocumentApprovalAction(props.family)

const visible = computed(() =>
  props.approval.status !== 'not_required'
  || props.approval.request_id !== null
  || props.approval.allowed_actions.length > 0
  || props.approval.blocked_actions.length > 0,
)

const actions = computed(() => readFinanceActions(props.approval))
const busy = computed(() => action.isPending.value || !!props.disabled)
const locked = computed(() => !hydrated.value || busy.value)

const confirming = ref<'reject' | 'withdraw' | null>(null)
const note = ref('')
const noteError = ref('')
const actionError = ref('')

watch(() => `${props.recordId}:${props.approval.request_id}:${props.approval.revision}:${props.approval.status}`, () => {
  confirming.value = null
  note.value = ''
  noteError.value = ''
})

const isApprovedRelease = computed(() => props.approval.status === 'approved')

async function run(work: () => Promise<unknown>) {
  if (locked.value) return
  actionError.value = ''
  try {
    await work()
    confirming.value = null
    note.value = ''
    noteError.value = ''
  } catch (cause) {
    actionError.value = financeErrorMessage(cause, financeApprovalErrorKey, t)
    if (cause instanceof ApiError && cause.status === 409) emit('conflict')
  }
}

function submitForApproval() {
  if (!actions.value.can('submit')) return
  void run(() => action.mutateAsync({
    id: props.recordId,
    action: 'submit',
    body: { document_revision: props.approval.document_revision },
  }))
}

function approveRequest() {
  if (!actions.value.can('approve') || props.approval.request_id === null || props.approval.revision === null) return
  void run(() => action.mutateAsync({
    id: props.recordId,
    action: 'approve',
    body: { request_id: props.approval.request_id!, revision: props.approval.revision! },
  }))
}

function openConfirm(kind: 'reject' | 'withdraw') {
  confirming.value = kind
  note.value = ''
  noteError.value = ''
  actionError.value = ''
}

function confirmDecision() {
  const kind = confirming.value
  if (!kind || props.approval.request_id === null || props.approval.revision === null) return
  const trimmed = note.value.trim()
  if (!trimmed) {
    noteError.value = t('finance.approval.actions.reasonRequired')
    return
  }
  noteError.value = ''
  if (kind === 'reject') {
    void run(() => action.mutateAsync({
      id: props.recordId,
      action: 'reject',
      body: { request_id: props.approval.request_id!, revision: props.approval.revision!, comment: trimmed },
    }))
  } else {
    void run(() => action.mutateAsync({
      id: props.recordId,
      action: 'withdraw',
      body: { request_id: props.approval.request_id!, revision: props.approval.revision!, reason: trimmed },
    }))
  }
}

function eventLabel(kind: string) {
  const key = `finance.approval.events.kinds.${kind}`
  return te(key) ? t(key) : kind
}
</script>

<template>
  <SharedRecordSection
    v-if="visible"
    variant="panel"
    :title="t('finance.approval.title')"
    data-testid="finance-approval-panel"
  >
    <div class="grid gap-3">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="flex flex-wrap items-center gap-2">
          <SharedStatusBadge
            :tone="FINANCE_APPROVAL_STATUS_TONE[approval.status]"
            :label="t(`finance.approval.status.${approval.status}`)"
            data-testid="finance-approval-status"
          />
          <SharedStatusBadge
            v-if="approval.frozen"
            tone="warning"
            :label="t('finance.approval.frozenBadge')"
            data-testid="finance-approval-frozen-badge"
          />
        </div>

        <div v-if="actions.offers('submit') || actions.offers('approve') || actions.offers('reject') || actions.offers('withdraw')" class="flex flex-wrap items-center gap-2">
          <UButton
            v-if="actions.offers('submit')"
            color="primary"
            size="sm"
            icon="i-lucide-send"
            :loading="action.isPending.value"
            :disabled="locked || !actions.can('submit')"
            :label="t('finance.approval.actions.submit')"
            data-testid="finance-approval-submit"
            @click="submitForApproval"
          />
          <UButton
            v-if="actions.offers('approve')"
            color="primary"
            size="sm"
            icon="i-lucide-check"
            :loading="action.isPending.value"
            :disabled="locked || !actions.can('approve')"
            :label="t('finance.approval.actions.approve')"
            data-testid="finance-approval-approve"
            @click="approveRequest"
          />
          <UButton
            v-if="actions.offers('reject')"
            color="error"
            variant="outline"
            size="sm"
            icon="i-lucide-x"
            :disabled="locked || !actions.can('reject')"
            :label="t('finance.approval.actions.reject')"
            data-testid="finance-approval-reject"
            @click="openConfirm('reject')"
          />
          <UButton
            v-if="actions.offers('withdraw')"
            color="neutral"
            variant="outline"
            size="sm"
            icon="i-lucide-undo-2"
            :disabled="locked || !actions.can('withdraw')"
            :label="t(isApprovedRelease ? 'finance.approval.actions.releaseApproved' : 'finance.approval.actions.withdraw')"
            data-testid="finance-approval-withdraw"
            @click="openConfirm('withdraw')"
          />
        </div>
      </div>

      <UAlert
        v-if="approval.frozen"
        color="warning"
        variant="subtle"
        icon="i-lucide-lock"
        :title="t('finance.approval.frozenNotice')"
        data-testid="finance-approval-frozen-notice"
      />

      <UAlert
        v-if="actionError"
        role="alert"
        color="error"
        variant="subtle"
        :title="actionError"
        data-testid="finance-approval-error"
      />

      <FinanceBlockedNotice :reasons="actions.reasons" />

      <SharedInlineConfirm
        v-if="confirming === 'reject'"
        color="error"
        :title="t('finance.approval.actions.rejectTitle')"
        :description="t('finance.approval.actions.rejectDescription')"
        :confirm-label="t('finance.approval.actions.reject')"
        :pending="action.isPending.value"
        :disabled="locked"
        data-testid="finance-approval-reject-confirm"
        @confirm="confirmDecision"
        @cancel="confirming = null"
      >
        <div class="mt-3">
          <UFormField
            name="finance-approval-reject-comment"
            :label="t('finance.approval.actions.rejectCommentLabel')"
            required
            :error="noteError || undefined"
          >
            <UTextarea
              v-model="note"
              class="w-full"
              :rows="3"
              :maxlength="4000"
              :placeholder="t('finance.approval.actions.rejectCommentPlaceholder')"
              :disabled="locked"
              data-testid="finance-approval-reject-comment"
            />
          </UFormField>
        </div>
      </SharedInlineConfirm>

      <SharedInlineConfirm
        v-if="confirming === 'withdraw'"
        color="warning"
        :title="t(isApprovedRelease ? 'finance.approval.actions.releaseTitle' : 'finance.approval.actions.withdrawTitle')"
        :description="t(isApprovedRelease ? 'finance.approval.actions.releaseDescription' : 'finance.approval.actions.withdrawDescription')"
        :confirm-label="t(isApprovedRelease ? 'finance.approval.actions.releaseApproved' : 'finance.approval.actions.withdraw')"
        :pending="action.isPending.value"
        :disabled="locked"
        data-testid="finance-approval-withdraw-confirm"
        @confirm="confirmDecision"
        @cancel="confirming = null"
      >
        <div class="mt-3">
          <UFormField
            name="finance-approval-withdraw-reason"
            :label="t('finance.approval.actions.reasonLabel')"
            required
            :error="noteError || undefined"
          >
            <UTextarea
              v-model="note"
              class="w-full"
              :rows="3"
              :maxlength="4000"
              :placeholder="t('finance.approval.actions.reasonPlaceholder')"
              :disabled="locked"
              data-testid="finance-approval-withdraw-reason"
            />
          </UFormField>
        </div>
      </SharedInlineConfirm>

      <div v-if="approval.steps?.length" class="grid gap-2" data-testid="finance-approval-steps">
        <p class="text-xs font-medium text-muted">{{ t('finance.approval.steps.title') }}</p>
        <ol class="grid gap-2">
          <SharedSubCard
            v-for="step in approval.steps"
            :key="step.sequence"
            as="li"
            class="flex flex-wrap items-center justify-between gap-3"
          >
            <div class="min-w-0 flex-1">
              <h3 class="text-sm font-semibold text-highlighted">{{ step.sequence }}. {{ step.name }}</h3>
              <p class="mt-1 flex min-w-0 items-center gap-2 text-sm text-muted">
                <SharedPersonAvatar v-if="step.reviewers.length" :people="step.reviewers" />
                <span class="min-w-0 truncate">
                  {{ step.reviewers.length ? joinList(step.reviewers.map(person => person.name), t) : (step.resolver_label ?? '') }}
                </span>
              </p>
            </div>
            <SharedStatusBadge
              size="sm"
              :tone="FINANCE_APPROVAL_STEP_TONE[step.status]"
              :label="t(`finance.approval.stepStatus.${step.status}`)"
            />
          </SharedSubCard>
        </ol>
      </div>
      <p v-else-if="approval.request_id !== null && approval.steps === null" class="text-sm text-muted" data-testid="finance-approval-restricted">
        {{ t('finance.approval.steps.restricted') }}
      </p>

      <div v-if="approval.events?.length" class="grid gap-2" data-testid="finance-approval-events">
        <p class="text-xs font-medium text-muted">{{ t('finance.approval.events.title') }}</p>
        <ol class="grid gap-2">
          <SharedSubCard v-for="event in approval.events" :key="event.id" as="li" class="grid gap-1 text-sm">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <span class="font-medium text-highlighted">{{ eventLabel(event.kind) }} · {{ event.actor.name }}</span>
              <bdi dir="ltr" class="text-xs tabular-nums text-muted">{{ formatDate(event.created_at) }}</bdi>
            </div>
            <p v-if="event.comment" class="whitespace-pre-line text-muted">{{ event.comment }}</p>
          </SharedSubCard>
        </ol>
      </div>
    </div>
  </SharedRecordSection>
</template>
