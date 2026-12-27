<script setup lang="ts">
import { PurchaseOrderApprovalModeSchema, PurchaseProcessMissingDetailsSchema, type PurchaseSettings } from '@liwan/contracts'
import { saveErrorMessage } from '@/utils/formFeedback'
import { formatThresholdInput, parseThresholdInput } from '@/composables/purchase/purchaseSettingsInput'
import { useCreateDefaultPurchaseProcess } from '@/composables/purchase/usePurchaseSettings'
import { usePurchaseSettingsCard } from '@/composables/purchase/usePurchaseSettingsCard'
import { useMe } from '@/composables/useMe'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'

// When a confirmed purchase order needs approval: never, always, or only above a limit in the main company currency
// (an order equal to the limit does not). The gate needs a published approval process that can decide; the card says
// whether there is one and, for the settings manager, creates the default two-stage process in one confirmed step. The
// process is an action of its own, outside the save bar. The mode binds every company while each has its own process, so
// only a manager of them all switches approval on, and the card names the other companies that block it.
const props = defineProps<{ settings: PurchaseSettings; canEdit: boolean; reloadSettings: () => Promise<PurchaseSettings> }>()
const { t } = useI18n()
const { me } = useMe()
const hydrated = useHydrated()
const { locked: supportLocked, reason: supportReason } = useApprovalSettingsLock()
const editable = computed(() => props.canEdit && !supportLocked.value)
const { draft, state, save, revert, reload, refusal } = usePurchaseSettingsCard(['order_approval', 'order_threshold'] as const, { settings: () => props.settings, reload: () => props.reloadSettings() })
const { mutateAsync: createProcess, isPending: creating } = useCreateDefaultPurchaseProcess()

// The limit is typed as text and written to the draft only while it reads as an amount, so a half-typed value never
// reaches the draft; the card then refuses to save until it is fixed.
const thresholdText = ref(formatThresholdInput(draft.value.order_threshold))
const thresholdIssue = computed(() => parseThresholdInput(thresholdText.value) === null)
const syncThresholdText = () => { thresholdText.value = formatThresholdInput(draft.value.order_threshold) }
watch(() => draft.value.order_threshold, (value) => {
  if (parseThresholdInput(thresholdText.value) !== value) thresholdText.value = formatThresholdInput(value)
})
function typeThreshold(text: string) {
  thresholdText.value = text
  const amount = parseThresholdInput(text)
  if (amount !== null) draft.value.order_threshold = amount
}
const submit = () => (thresholdIssue.value ? undefined : save())
const revertAll = () => { revert(); syncThresholdText() }
const reloadAll = async () => { await reload(); syncThresholdText() }

const locked = computed(() => !hydrated.value || !editable.value || state.value.saving || state.value.reloading)
const managesEveryCompany = computed(() => props.settings.approval.blocked_companies !== null)
const modeItems = computed(() => PurchaseOrderApprovalModeSchema.options.map(value => ({
  value,
  label: t(`purchaseSettings.approval.options.${value}`),
  description: t(`purchaseSettings.approval.options.${value}Hint`),
  ...(editable.value && !managesEveryCompany.value && value !== 'off' ? { disabled: true, disabledReason: t('purchaseSettings.approval.everyCompanyManager') } : {}),
})))
const modeError = computed(() => {
  if (refusal.value?.field !== 'order_approval') return undefined
  const missing = PurchaseProcessMissingDetailsSchema.safeParse(refusal.value.details)
  if (missing.success) return t('purchaseSettings.approval.processMissingIn', { companies: joinList(missing.data.companies.map(company => company.name), t) })
  return state.value.message || undefined
})
const thresholdError = computed(() => {
  if (thresholdIssue.value) return t('purchaseSettings.approval.thresholdInvalid')
  return refusal.value?.field === 'order_threshold' ? state.value.message || undefined : undefined
})
const currency = computed(() => props.settings.currency)

const process = computed(() => props.settings.approval)
const processText = computed(() => {
  if (!process.value.process) return t('purchaseSettings.approval.process.none')
  return t(process.value.ready ? 'purchaseSettings.approval.process.ready' : 'purchaseSettings.approval.process.notReady', { name: process.value.process.name })
})
// The working company's own state is the process row above them.
const otherBlocked = computed(() => (process.value.blocked_companies ?? []).filter(company => company.id !== me.value?.company?.id))
const confirming = ref(false)
const processError = ref('')
async function createDefault() {
  processError.value = ''
  try {
    await createProcess()
    confirming.value = false
  } catch (error) {
    confirming.value = false
    processError.value = saveErrorMessage(error, t('errors.generic'), t('errors.saveUncertain'))
  }
}
</script>

<template>
  <SharedSettingsCard id="approval" v-bind="state" :title="t('purchaseSettings.approval.title')" :description="supportReason ?? t('purchaseSettings.approval.hint')" :can-edit="editable" data-testid="purchase-approval-card" @save="submit" @revert="revertAll" @reload="reloadAll">
    <UFormField :label="t('purchaseSettings.approval.mode')" :help="t('purchaseSettings.approval.modeHint')" :error="modeError">
      <SharedOptionCards v-model="draft.order_approval" :options="modeItems" :disabled="locked" :label="t('purchaseSettings.approval.mode')" data-testid="purchase-order-approval" />
    </UFormField>
    <div class="liwan-auto-grid [--liwan-auto-grid-min:14rem]">
      <SharedMoneyField
        :model-value="thresholdText"
        name="order_threshold"
        :label="t('purchaseSettings.approval.threshold')"
        :unit="currency.symbol || currency.name"
        :unit-label="currency.name"
        :help="t('purchaseSettings.approval.thresholdHint')"
        :error="thresholdError"
        :disabled="locked || draft.order_approval !== 'above_threshold'"
        data-testid="purchase-order-threshold"
        @update:model-value="typeThreshold"
      />
    </div>
    <SharedSettingRow :label="t('purchaseSettings.approval.process.title')" :description="processText">
      <SharedStatusBadge :tone="process.ready ? 'success' : 'warning'" :label="t(process.ready ? 'purchaseSettings.approval.process.readyBadge' : 'purchaseSettings.approval.process.notReadyBadge')" data-testid="purchase-approval-process-status" />
    </SharedSettingRow>
    <div v-if="editable && !process.ready" class="grid gap-3">
      <UButton v-if="!confirming" color="neutral" variant="outline" icon="i-lucide-workflow" :label="t('purchaseSettings.approval.process.create')" :disabled="!hydrated || creating" data-testid="purchase-create-default-process" @click="confirming = true" />
      <SharedInlineConfirm
        v-else
        color="primary"
        :title="t('purchaseSettings.approval.process.confirmTitle')"
        :description="t('purchaseSettings.approval.process.confirmBody')"
        :confirm-label="t('purchaseSettings.approval.process.confirmAction')"
        :pending="creating"
        @cancel="confirming = false"
        @confirm="createDefault"
      />
      <UAlert v-if="processError" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="processError" data-testid="purchase-default-process-error" />
    </div>
    <SharedSettingRow v-for="company in otherBlocked" :key="company.id" :label="company.name" :description="t(`purchaseSettings.approval.blocked.${company.reason}Hint`)" data-testid="purchase-approval-blocked-company">
      <SharedStatusBadge tone="warning" :label="t(`purchaseSettings.approval.blocked.${company.reason}`)" />
    </SharedSettingRow>
  </SharedSettingsCard>
</template>
