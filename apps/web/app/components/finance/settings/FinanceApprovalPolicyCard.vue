<script setup lang="ts">
import {
  FinanceBranchPolicySchema,
  FinancePaymentPostingModeSchema,
  FinancePostingKindSchema,
  type FinanceBranchPolicy,
  type FinanceCustomerInvoicePolicy,
  type FinancePaymentPostingMode,
  type FinancePostingKind,
  type FinancePostingPolicy,
  type FinanceSettings,
  type FinanceSettingsPatch,
} from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { saveErrorMessage } from '@/utils/formFeedback'
import { useSaveFinanceSettings } from '@/composables/finance/useFinanceSettings'
import FinanceApprovalPolicyKindRow from './FinanceApprovalPolicyKindRow.vue'

const props = defineProps<{
  settings: FinanceSettings
  currency: string
  canEdit: boolean
  reloadSettings: () => Promise<FinanceSettings>
}>()

const { t } = useI18n()
const { me } = useMe()
const hydrated = useHydrated()
const { mutateAsync: save, isPending: saving } = useSaveFinanceSettings()

type PolicyMapDraft = {
  customer_invoice: FinanceCustomerInvoicePolicy
  vendor_bill: FinancePostingPolicy
  payment: FinancePostingPolicy
  entry: FinancePostingPolicy
  payroll_entry?: FinancePostingPolicy
  salary_payment?: FinancePostingPolicy
  expense_entry?: FinancePostingPolicy
  expense_payment?: FinancePostingPolicy
}

function clonePolicy(source: FinanceSettings['policy']): PolicyMapDraft {
  return {
    customer_invoice: { ...source.customer_invoice },
    vendor_bill: { ...source.vendor_bill },
    payment: { ...source.payment },
    entry: { ...source.entry },
    ...(source.payroll_entry ? { payroll_entry: { ...source.payroll_entry } } : {}),
    ...(source.salary_payment ? { salary_payment: { ...source.salary_payment } } : {}),
    ...(source.expense_entry ? { expense_entry: { ...source.expense_entry } } : {}),
    ...(source.expense_payment ? { expense_payment: { ...source.expense_payment } } : {}),
  }
}

const paymentPostingMode = ref<FinancePaymentPostingMode>(props.settings.payment_posting_mode)
const maxAgeText = ref<string>(props.settings.approved_invoice_max_age_days === null ? '' : String(props.settings.approved_invoice_max_age_days))
const policyDraft = ref<PolicyMapDraft>(clonePolicy(props.settings.policy))

const conflict = ref(false)
const reloading = ref(false)
const reloadFailed = ref(false)
const error = ref<unknown>(null)
const fieldErrors = ref<Record<string, string>>({})
const paymentModeConflict = ref(false)
const confirmingDisableApproval = ref(false)
const confirmingOwn = ref(false)

function syncFromSettings(next: FinanceSettings) {
  paymentPostingMode.value = next.payment_posting_mode
  maxAgeText.value = next.approved_invoice_max_age_days === null ? '' : String(next.approved_invoice_max_age_days)
  policyDraft.value = clonePolicy(next.policy)
  fieldErrors.value = {}
  paymentModeConflict.value = false
  confirmingDisableApproval.value = false
}

const editablePolicies = computed(() => props.canEdit && !props.settings.policy_read_only && !props.settings.policy_inherited)
const isBranch = computed(() =>
  props.settings.policy_inherited
  || props.settings.own_policy !== null
  || (me.value ? !me.value.is_root_company : false),
)
const locked = computed(() => !hydrated.value || !props.canEdit || saving.value || reloading.value)

const visibleKinds = computed<FinancePostingKind[]>(() =>
  FinancePostingKindSchema.options.filter(kind => props.settings.policy[kind] !== undefined),
)

const branchPolicyItems = computed(() => FinanceBranchPolicySchema.options.map(value => ({
  value,
  label: t(`finance.settings.approvals.branchPolicy.options.${value}`),
})))

const paymentModeItems = computed(() => FinancePaymentPostingModeSchema.options.map(value => ({
  value,
  label: t(`finance.settings.approvals.paymentPostingMode.options.${value}`),
})))

const parsedMaxAge = computed<number | null | 'invalid'>(() => {
  const trimmed = maxAgeText.value.trim()
  if (trimmed === '') return null
  if (!/^\d+$/.test(trimmed)) return 'invalid'
  return Number(trimmed)
})

function buildPolicyPatch(): FinanceSettingsPatch['policy'] {
  const patch: NonNullable<FinanceSettingsPatch['policy']> = {}
  for (const kind of visibleKinds.value) {
    const original = props.settings.policy[kind]
    const current = policyDraft.value[kind]
    if (!original || !current) continue
    const diff: Record<string, unknown> = {}
    if (current.segregation !== original.segregation) diff.segregation = current.segregation
    if (current.approval !== original.approval) diff.approval = current.approval
    if (current.threshold !== original.threshold) diff.threshold = current.threshold
    if (current.process_id !== original.process_id) diff.process_id = current.process_id
    if (kind === 'customer_invoice' && 'invoice_date_on_post' in current && 'invoice_date_on_post' in original) {
      if (current.invoice_date_on_post !== original.invoice_date_on_post) {
        diff.invoice_date_on_post = current.invoice_date_on_post
      }
    }
    if (Object.keys(diff).length > 0) {
      patch[kind] = diff as never
    }
  }
  return Object.keys(patch).length > 0 ? patch : undefined
}

function buildPatch(overridePaymentMode?: FinancePaymentPostingMode): FinanceSettingsPatch | null {
  const nextPaymentMode = overridePaymentMode ?? paymentPostingMode.value
  const policy = buildPolicyPatch()
  const maxAge = parsedMaxAge.value
  const changedPaymentMode = nextPaymentMode !== props.settings.payment_posting_mode ? nextPaymentMode : undefined
  const changedMaxAge = maxAge !== 'invalid' && maxAge !== props.settings.approved_invoice_max_age_days ? maxAge : undefined
  if (!policy && changedPaymentMode === undefined && changedMaxAge === undefined) return null
  return {
    ...(changedPaymentMode !== undefined ? { payment_posting_mode: changedPaymentMode } : {}),
    ...(changedMaxAge !== undefined ? { approved_invoice_max_age_days: changedMaxAge } : {}),
    ...(policy ? { policy } : {}),
    revision: props.settings.revision,
    effective_source_revision: props.settings.effective_source_revision,
  }
}

const dirty = computed(() => {
  if (!editablePolicies.value) return false
  if (parsedMaxAge.value === 'invalid') return true
  return buildPatch() !== null
})

watch(
  () => `${props.settings.revision}:${props.settings.effective_source_revision}`,
  () => {
    if (!dirty.value) syncFromSettings(props.settings)
  },
)

const turnsOffAnyApproval = computed(() => visibleKinds.value.some((kind) => {
  const orig = props.settings.policy[kind]
  const curr = policyDraft.value[kind]
  return orig && curr && orig.approval !== 'off' && curr.approval === 'off'
}))

const message = computed(() => error.value ? saveErrorMessage(error.value, t('errors.generic'), t('errors.saveUncertain')) : '')

function updateKindPolicy(kind: FinancePostingKind, patch: Partial<FinanceCustomerInvoicePolicy>) {
  const current = policyDraft.value[kind]
  if (!current) return
  policyDraft.value = {
    ...policyDraft.value,
    [kind]: { ...current, ...patch },
  }
  paymentModeConflict.value = false
  for (const key of Object.keys(patch)) {
    delete fieldErrors.value[`policy.${kind}.${key}`]
  }
}

function handleProcessCreated(kind: FinancePostingKind, processId: number) {
  const current = policyDraft.value[kind]
  if (current && current.process_id === null) {
    policyDraft.value = { ...policyDraft.value, [kind]: { ...current, process_id: processId } }
  }
}

function revert() {
  syncFromSettings(props.settings)
  error.value = null
}

async function reload() {
  reloading.value = true
  reloadFailed.value = false
  try {
    const fresh = await props.reloadSettings()
    syncFromSettings(fresh)
    conflict.value = false
    error.value = null
  } catch {
    reloadFailed.value = true
  } finally {
    reloading.value = false
  }
}

async function commitSave(overridePaymentMode?: FinancePaymentPostingMode) {
  if (locked.value || !editablePolicies.value) return
  fieldErrors.value = {}
  error.value = null
  paymentModeConflict.value = false

  if (parsedMaxAge.value === 'invalid') {
    fieldErrors.value.approved_invoice_max_age_days = t('finance.settings.approvals.approvedInvoiceMaxAge.hint')
    return
  }

  const patch = buildPatch(overridePaymentMode)
  if (!patch) return

  try {
    const saved = await save(patch)
    syncFromSettings(saved)
  } catch (cause) {
    if (cause instanceof ApiError && cause.status === 409) {
      conflict.value = true
      error.value = cause
    } else if (cause instanceof ApiError && cause.status === 422 && cause.field === 'payment_posting_mode') {
      paymentModeConflict.value = true
      fieldErrors.value.payment_posting_mode = saveErrorMessage(cause, t('errors.generic'), t('errors.saveUncertain'))
    } else if (cause instanceof ApiError && cause.status === 422 && cause.field) {
      fieldErrors.value[cause.field] = saveErrorMessage(cause, t('errors.generic'), t('errors.saveUncertain'))
      error.value = cause
    } else {
      error.value = cause
    }
    confirmingDisableApproval.value = false
  }
}

function requestSave() {
  if (turnsOffAnyApproval.value && props.settings.pending_approval_count > 0) {
    confirmingDisableApproval.value = true
    return
  }
  void commitSave()
}

function switchPaymentModeAndSave() {
  paymentPostingMode.value = 'draft_then_post'
  void commitSave('draft_then_post')
}

async function onBranchPolicyChange(value: unknown) {
  const next = value as FinanceBranchPolicy
  if (locked.value || next === props.settings.branch_policy) return
  if (next === 'own') {
    confirmingOwn.value = true
    return
  }
  error.value = null
  try {
    const saved = await save({
      branch_policy: 'inherit_parent',
      revision: props.settings.revision,
      effective_source_revision: props.settings.effective_source_revision,
    })
    syncFromSettings(saved)
  } catch (cause) {
    error.value = cause
    conflict.value = cause instanceof ApiError && cause.status === 409
  }
}

async function confirmSwitchToOwn() {
  if (locked.value) return
  error.value = null
  try {
    const saved = await save({
      branch_policy: 'own',
      confirm_own: true,
      revision: props.settings.revision,
      effective_source_revision: props.settings.effective_source_revision,
    })
    confirmingOwn.value = false
    syncFromSettings(saved)
  } catch (cause) {
    error.value = cause
    conflict.value = cause instanceof ApiError && cause.status === 409
    confirmingOwn.value = false
  }
}
</script>

<template>
  <SharedSettingsCard
    id="approvals"
    :title="t('finance.settings.approvals.title')"
    :description="t('finance.settings.approvals.hint')"
    :can-edit="editablePolicies"
    :dirty="dirty"
    :saving="saving"
    :reloading="reloading"
    :conflict="conflict"
    :reload-failed="reloadFailed"
    :message="message"
    data-testid="finance-approval-policies"
    @save="requestSave"
    @revert="revert"
    @reload="reload"
  >
    <UAlert
      v-if="!settings.modules.approvals"
      color="info"
      variant="subtle"
      icon="i-lucide-info"
      :title="t('finance.settings.approvals.dormantNotice')"
      data-testid="finance-approvals-dormant-notice"
    />

    <UAlert
      v-if="settings.policy_inherited"
      color="info"
      variant="subtle"
      icon="i-lucide-git-branch"
      :title="t('finance.settings.approvals.branchPolicy.inheritedNotice', { company: settings.policy_source.name })"
      data-testid="finance-approvals-inherited-notice"
    />

    <SharedSettingRow
      v-if="isBranch"
      :label="t('finance.settings.approvals.branchPolicy.label')"
    >
      <USelect
        :model-value="settings.branch_policy"
        :items="branchPolicyItems"
        class="w-64 max-w-full"
        :disabled="locked"
        :aria-label="t('finance.settings.approvals.branchPolicy.label')"
        data-testid="finance-branch-policy-select"
        @update:model-value="onBranchPolicyChange"
      />
    </SharedSettingRow>

    <SharedInlineConfirm
      v-if="confirmingOwn"
      color="warning"
      :title="t('finance.settings.approvals.branchPolicy.confirmOwnTitle')"
      :description="t('finance.settings.approvals.branchPolicy.confirmOwnDescription', { company: settings.policy_source.name })"
      :confirm-label="t('finance.settings.approvals.branchPolicy.confirmOwnAction')"
      :pending="saving"
      :disabled="locked"
      data-testid="finance-branch-policy-confirm-own"
      @confirm="confirmSwitchToOwn"
      @cancel="confirmingOwn = false"
    >
      <div v-if="settings.own_policy" class="mt-3 grid gap-2 text-sm">
        <p class="font-medium text-highlighted">{{ t('finance.settings.approvals.branchPolicy.ownPreviewTitle') }}</p>
        <p class="text-muted">
          {{ t('finance.settings.approvals.paymentPostingMode.label') }}:
          <strong class="text-highlighted">{{ t(`finance.settings.approvals.paymentPostingMode.options.${settings.own_policy.payment_posting_mode}`) }}</strong>
        </p>
        <ul class="grid gap-1 text-muted">
          <li v-for="kind in visibleKinds" :key="kind">
            <template v-if="settings.own_policy.policy[kind]">
              {{ t(`finance.settings.approvals.kinds.${kind}`) }}:
              {{ t(`finance.settings.approvals.segregation.${settings.own_policy.policy[kind]!.segregation}`) }} ·
              {{ t(`finance.settings.approvals.approval.${settings.own_policy.policy[kind]!.approval}`) }}
            </template>
          </li>
        </ul>
      </div>
    </SharedInlineConfirm>

    <UAlert
      v-if="paymentModeConflict"
      role="alert"
      color="warning"
      variant="subtle"
      icon="i-lucide-triangle-alert"
      :title="t('finance.settings.approvals.paymentPostingMode.conflictTitle')"
      :description="t('finance.settings.approvals.paymentPostingMode.conflictDescription')"
      data-testid="finance-approvals-payment-mode-conflict"
    >
      <template #actions>
        <UButton
          type="button"
          color="primary"
          size="sm"
          :disabled="locked"
          :loading="saving"
          :label="t('finance.settings.approvals.paymentPostingMode.switchToDraftAndSave')"
          data-testid="finance-approvals-switch-draft-mode"
          @click="switchPaymentModeAndSave"
        />
      </template>
    </UAlert>

    <div class="liwan-auto-grid gap-4">
      <UFormField
        name="payment_posting_mode"
        :label="t('finance.settings.approvals.paymentPostingMode.label')"
        :description="t('finance.settings.approvals.paymentPostingMode.hint')"
        :error="fieldErrors.payment_posting_mode"
      >
        <USelect
          :model-value="paymentPostingMode"
          :items="paymentModeItems"
          class="w-full"
          :disabled="locked || !editablePolicies"
          :aria-label="t('finance.settings.approvals.paymentPostingMode.label')"
          data-testid="finance-payment-posting-mode-select"
          @update:model-value="value => { paymentPostingMode = value as FinancePaymentPostingMode; paymentModeConflict = false; delete fieldErrors.payment_posting_mode }"
        />
      </UFormField>

      <UFormField
        name="approved_invoice_max_age_days"
        :label="t('finance.settings.approvals.approvedInvoiceMaxAge.label')"
        :description="t('finance.settings.approvals.approvedInvoiceMaxAge.hint')"
        :error="fieldErrors.approved_invoice_max_age_days"
      >
        <UInput
          v-model="maxAgeText"
          inputmode="numeric"
          class="w-full tabular-nums"
          :placeholder="t('finance.settings.approvals.approvedInvoiceMaxAge.placeholder')"
          :disabled="locked || !editablePolicies || !settings.modules.approvals"
          data-testid="finance-approved-invoice-max-age"
        />
      </UFormField>
    </div>

    <ul class="grid gap-3">
      <FinanceApprovalPolicyKindRow
        v-for="kind in visibleKinds"
        :key="kind"
        :kind="kind"
        :policy="policyDraft[kind]!"
        :currency="currency"
        :approvals-enabled="settings.modules.approvals"
        :can-edit="editablePolicies"
        :settings-revision="settings.revision"
        :field-errors="fieldErrors"
        :saving="saving"
        @update="patch => updateKindPolicy(kind, patch)"
        @process-created="id => handleProcessCreated(kind, id)"
        @conflict="conflict = true"
      />
    </ul>

    <SharedInlineConfirm
      v-if="confirmingDisableApproval"
      color="warning"
      :title="t('finance.settings.approvals.disableKindApproval.title')"
      :description="t('finance.settings.approvals.disableKindApproval.description')"
      :confirm-label="t('finance.settings.approvals.disableKindApproval.confirm')"
      :pending="saving"
      :disabled="locked"
      data-testid="finance-approvals-disable-kind-confirm"
      @confirm="commitSave()"
      @cancel="confirmingDisableApproval = false"
    />
  </SharedSettingsCard>
</template>
