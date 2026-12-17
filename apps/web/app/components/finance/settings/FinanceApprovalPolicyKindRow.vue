<script setup lang="ts">
import {
  FinanceApprovalModeSchema,
  FinanceInvoiceDateOnPostSchema,
  FinanceSegregationModeSchema,
  type FinanceApprovalMode,
  type FinanceCustomerInvoicePolicy,
  type FinanceInvoiceDateOnPost,
  type FinancePostingKind,
  type FinancePostingPolicy,
  type FinanceSegregationMode,
} from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { saveErrorMessage } from '@/utils/formFeedback'
import { useCreateDefaultFinanceApprovalProcess, useFinanceApprovalProcessBinding } from '@/composables/finance/useFinanceApprovals'

const props = defineProps<{
  kind: FinancePostingKind
  policy: FinancePostingPolicy | FinanceCustomerInvoicePolicy
  currency: string
  approvalsEnabled: boolean
  canEdit: boolean
  settingsRevision: number
  fieldErrors: Record<string, string>
  saving: boolean
}>()

const emit = defineEmits<{
  update: [patch: Partial<FinanceCustomerInvoicePolicy>]
  processCreated: [processId: number]
  conflict: []
}>()

const { t } = useI18n()
const hydrated = useHydrated()
const NONE = '__none__'

const binding = useFinanceApprovalProcessBinding(
  () => props.kind,
  () => props.approvalsEnabled,
)
const createDefault = useCreateDefaultFinanceApprovalProcess()
const processError = ref('')
const processCreatedNotice = ref(false)

const locked = computed(() => !hydrated.value || !props.canEdit || props.saving)
const approvalLocked = computed(() => locked.value || !props.approvalsEnabled)

const segregationItems = computed(() => FinanceSegregationModeSchema.options.map(value => ({
  value,
  label: t(`finance.settings.approvals.segregation.${value}`),
  disabled: value === 'create_approve_post' && !props.approvalsEnabled,
})))

const approvalItems = computed(() => FinanceApprovalModeSchema.options.map(value => ({
  value,
  label: t(`finance.settings.approvals.approval.${value}`),
})))

const dateOnPostItems = computed(() => FinanceInvoiceDateOnPostSchema.options.map(value => ({
  value,
  label: t(`finance.settings.approvals.invoiceDateOnPost.${value}`),
})))

const processItems = computed(() => {
  const list = binding.data.value?.processes ?? []
  const items = list.map(item => ({ value: String(item.id), label: item.name }))
  if (props.policy.process_id !== null && !list.some(item => item.id === props.policy.process_id)) {
    const bound = binding.data.value?.process
    items.unshift({
      value: String(props.policy.process_id),
      label: bound && bound.id === props.policy.process_id ? bound.name : `#${props.policy.process_id}`,
    })
  }
  return [{ value: NONE, label: t('finance.settings.approvals.process.none') }, ...items]
})

const selectedProcessValue = computed(() => (props.policy.process_id === null ? NONE : String(props.policy.process_id)))

const editHref = computed(() => {
  const href = binding.data.value?.href
  if (!href || !binding.data.value?.can_manage || props.policy.process_id === null) return null
  return { path: href, query: { process_id: String(props.policy.process_id) } }
})

const canCreateDefault = computed(() =>
  props.approvalsEnabled
  && props.canEdit
  && binding.data.value?.can_manage === true
  && props.policy.process_id === null,
)

const isCustomerInvoice = computed(() => props.kind === 'customer_invoice')
const invoiceDateOnPost = computed<FinanceInvoiceDateOnPost>(() =>
  'invoice_date_on_post' in props.policy ? props.policy.invoice_date_on_post : 'keep',
)

const errorFor = (field: string) => props.fieldErrors[`policy.${props.kind}.${field}`]

function onSegregationChange(value: unknown) {
  const segregation = value as FinanceSegregationMode
  emit('update', { segregation })
}

function onApprovalChange(value: unknown) {
  const approval = value as FinanceApprovalMode
  emit('update', { approval })
}

function onThresholdChange(value: unknown) {
  const raw = String(value ?? '').trim()
  const parsed = raw === '' ? 0 : Number(raw)
  if (Number.isFinite(parsed) && parsed >= 0) {
    emit('update', { threshold: parsed })
  }
}

function onProcessChange(value: unknown) {
  const raw = String(value ?? NONE)
  emit('update', { process_id: raw === NONE ? null : Number(raw) })
}

function onInvoiceDateOnPostChange(value: unknown) {
  emit('update', { invoice_date_on_post: value as FinanceInvoiceDateOnPost })
}

async function handleCreateDefault() {
  if (approvalLocked.value || createDefault.isPending.value) return
  processError.value = ''
  processCreatedNotice.value = false
  try {
    const result = await createDefault.mutateAsync({ kind: props.kind, revision: props.settingsRevision })
    processCreatedNotice.value = true
    if (result.process) emit('processCreated', result.process.id)
  } catch (cause) {
    if (cause instanceof ApiError && cause.status === 409) {
      emit('conflict')
    } else {
      processError.value = saveErrorMessage(cause, t('errors.generic'), t('errors.saveUncertain'))
    }
  }
}
</script>

<template>
  <SharedSubCard as="li" class="grid gap-3" :data-testid="`finance-approval-policy-${kind}`">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h3 class="text-sm font-semibold text-highlighted">{{ t(`finance.settings.approvals.kinds.${kind}`) }}</h3>
      <div class="flex flex-wrap items-center gap-2">
        <UButton
          v-if="canCreateDefault"
          type="button"
          color="neutral"
          variant="outline"
          size="xs"
          icon="i-lucide-plus"
          :disabled="approvalLocked || createDefault.isPending.value"
          :loading="createDefault.isPending.value"
          :label="t('finance.settings.approvals.process.createDefault')"
          :data-testid="`finance-approval-create-default-${kind}`"
          @click="handleCreateDefault"
        />
        <UButton
          v-if="editHref"
          color="neutral"
          variant="outline"
          size="xs"
          icon="i-lucide-pencil"
          :to="editHref"
          :label="t('finance.settings.approvals.process.edit')"
          :data-testid="`finance-approval-edit-process-${kind}`"
        />
      </div>
    </div>

    <UAlert v-if="processError" role="alert" color="error" variant="subtle" :title="processError" />
    <UAlert v-if="processCreatedNotice" color="success" variant="subtle" icon="i-lucide-check-circle-2" :title="t('finance.settings.approvals.process.created')" />

    <div class="liwan-auto-grid gap-4">
      <UFormField
        :name="`policy.${kind}.segregation`"
        :label="t('finance.settings.approvals.fields.segregation')"
        :error="errorFor('segregation')"
      >
        <USelect
          :model-value="policy.segregation"
          :items="segregationItems"
          class="w-full"
          :disabled="locked"
          :aria-label="t('finance.settings.approvals.fields.segregation')"
          :data-testid="`finance-policy-${kind}-segregation`"
          @update:model-value="onSegregationChange"
        />
      </UFormField>

      <UFormField
        :name="`policy.${kind}.approval`"
        :label="t('finance.settings.approvals.fields.approval')"
        :error="errorFor('approval')"
      >
        <USelect
          :model-value="policy.approval"
          :items="approvalItems"
          class="w-full"
          :disabled="approvalLocked"
          :aria-label="t('finance.settings.approvals.fields.approval')"
          :data-testid="`finance-policy-${kind}-approval`"
          @update:model-value="onApprovalChange"
        />
      </UFormField>

      <UFormField
        v-if="policy.approval === 'above_threshold'"
        :name="`policy.${kind}.threshold`"
        :label="`${t('finance.settings.approvals.fields.threshold')} (${currency})`"
        :error="errorFor('threshold')"
      >
        <UInput
          :model-value="String(policy.threshold)"
          inputmode="decimal"
          class="w-full tabular-nums"
          :disabled="approvalLocked"
          :data-testid="`finance-policy-${kind}-threshold`"
          @update:model-value="onThresholdChange"
        />
      </UFormField>

      <UFormField
        v-if="approvalsEnabled"
        :name="`policy.${kind}.process_id`"
        :label="t('finance.settings.approvals.fields.process')"
        :description="!binding.data.value?.processes.length && policy.process_id === null ? t('finance.settings.approvals.process.noProcessHint') : undefined"
        :error="errorFor('process_id')"
      >
        <USelect
          :model-value="selectedProcessValue"
          :items="processItems"
          class="w-full"
          :disabled="approvalLocked || binding.isPending.value"
          :loading="binding.isPending.value"
          :aria-label="t('finance.settings.approvals.fields.process')"
          :data-testid="`finance-policy-${kind}-process`"
          @update:model-value="onProcessChange"
        />
      </UFormField>

      <UFormField
        v-if="isCustomerInvoice"
        :name="`policy.${kind}.invoice_date_on_post`"
        :label="t('finance.settings.approvals.fields.invoiceDateOnPost')"
        :error="errorFor('invoice_date_on_post')"
      >
        <USelect
          :model-value="invoiceDateOnPost"
          :items="dateOnPostItems"
          class="w-full"
          :disabled="locked"
          :aria-label="t('finance.settings.approvals.fields.invoiceDateOnPost')"
          :data-testid="`finance-policy-${kind}-invoice-date-on-post`"
          @update:model-value="onInvoiceDateOnPostChange"
        />
      </UFormField>
    </div>
  </SharedSubCard>
</template>
