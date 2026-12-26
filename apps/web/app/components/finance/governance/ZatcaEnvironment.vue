<script setup lang="ts">
import type { FinanceZatcaStatus } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { useSetZatcaMode } from '@/composables/finance/useFinanceZatca'
import { confirmationName, modeErrorLink, modeRequest, nextModes, staleTestDocuments } from './zatcaModeSwitch'
import { zatcaErrorMessage } from './zatcaOnboarding'

// The ZATCA environment of the company and, for a user who may change it, the one-way switch: choose a later environment,
// type its exact name, acknowledge the test documents when a test environment accepted any, and for production accept the
// responsibility split before the inline confirmation. A branch only shows the environment of its root company.
const props = defineProps<{ mode: FinanceZatcaStatus['api_mode']; testDocuments: number; editable: boolean }>()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()

const targets = computed(() => nextModes(props.mode))
const canSwitch = computed(() => props.editable && can('finance.zatca.environment') && targets.value.length > 0)
const open = ref(false)
const target = ref<FinanceZatcaStatus['api_mode'] | null>(null)
const confirmation = ref('')
const acknowledged = ref(false)
const testDocumentsCount = ref(props.testDocuments)
const testDocumentsAcknowledged = ref(false)
const confirming = ref(false)
const failure = ref<unknown>(null)
const { mutateAsync: switchMode, isPending } = useSetZatcaMode()

const targetItems = computed(() => targets.value.map(value => ({ value, label: t(`financeGovernance.zatca.environment.modes.${value}`) })))
const request = computed(() => target.value
  ? modeRequest(target.value, confirmation.value, acknowledged.value, { count: testDocumentsCount.value, acknowledged: testDocumentsAcknowledged.value })
  : null)
const note = computed(() => props.mode === 'prod' ? 'locked' : props.editable ? 'resetNote' : 'rootOnly')
const branchFailure = computed(() => {
  if (!(failure.value instanceof ApiError)) return null
  const branch = failure.value.details?.branch
  if (!branch || typeof branch !== 'object' || !('name' in branch) || typeof branch.name !== 'string') return null
  const correction = failure.value.code === 'company_profile_incomplete' ? 'branchCompany'
    : failure.value.code === 'zatca_backlog_pending' ? 'branchBacklog' : null
  return correction ? { name: branch.name, correction } : null
})
const link = computed(() => branchFailure.value ? null : modeErrorLink(failure.value))

// The count on the page follows the server; an acknowledgement belongs to the count the user saw.
watch(() => props.testDocuments, count => setTestDocuments(count))
function setTestDocuments(count: number) {
  if (count !== testDocumentsCount.value) testDocumentsAcknowledged.value = false
  testDocumentsCount.value = count
}

function start() {
  failure.value = null
  target.value = targets.value[0] ?? null
  open.value = true
}
function close() {
  open.value = false
  confirming.value = false
  confirmation.value = ''
  acknowledged.value = false
  testDocumentsAcknowledged.value = false
}
function pick(value: FinanceZatcaStatus['api_mode'] | null) {
  target.value = value
  confirmation.value = ''
  acknowledged.value = false
  testDocumentsAcknowledged.value = false
}
function review() {
  if (hydrated.value && request.value) confirming.value = true
}
async function submit() {
  if (!hydrated.value || isPending.value || !request.value || !can('finance.zatca.environment')) return
  try {
    await switchMode(request.value)
    failure.value = null
    close()
  } catch (cause) {
    failure.value = cause
    confirming.value = false
    const fresh = staleTestDocuments(cause)
    if (fresh !== null) setTestDocuments(fresh)
  }
}
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('financeGovernance.zatca.environment.title')" data-testid="finance-zatca-environment">
    <p class="font-semibold" data-testid="finance-zatca-mode">{{ t(`financeGovernance.zatca.environment.modes.${mode}`) }}</p>
    <p class="mt-1 text-sm text-muted">{{ t(`financeGovernance.zatca.environment.${note}`) }}</p>
    <p v-if="testDocuments > 0 && !open" class="mt-1 text-sm text-muted" data-testid="finance-zatca-test-documents-note">{{ t('financeGovernance.zatca.environment.testDocuments.count', { count: testDocuments }, testDocuments) }}</p>
    <UButton v-if="canSwitch && !open" class="mt-3" color="neutral" variant="outline" icon="i-lucide-arrow-left-right" :disabled="!hydrated" :label="t('financeGovernance.zatca.environment.change')" data-testid="finance-zatca-mode-open" @click="start" />
    <form v-if="open" class="liwan-form mt-3" data-testid="finance-zatca-mode-form" @submit.prevent="review">
      <UFormField :label="t('financeGovernance.zatca.environment.target')" name="finance-zatca-target">
        <URadioGroup :model-value="target ?? undefined" :items="targetItems" :disabled="!hydrated || isPending || confirming" @update:model-value="pick($event as typeof target)" />
      </UFormField>
      <UFormField v-if="target" :label="t('financeGovernance.zatca.environment.confirmLabel', { name: confirmationName(target) })" :help="t('financeGovernance.zatca.environment.confirmHelp')" name="finance-zatca-confirmation">
        <UInput v-model="confirmation" class="w-full md:w-64" dir="ltr" autocomplete="off" :placeholder="confirmationName(target)" :disabled="!hydrated || isPending || confirming" />
      </UFormField>
      <div v-if="target === 'prod'" class="grid gap-2 rounded-inner border border-default p-3 text-sm" data-testid="finance-zatca-responsibility">
        <p class="font-semibold">{{ t('financeGovernance.zatca.environment.responsibility.title') }}</p>
        <p><span class="font-medium">{{ t('financeGovernance.zatca.environment.responsibility.customerTitle') }}</span> {{ t('financeGovernance.zatca.environment.responsibility.customer') }}</p>
        <p><span class="font-medium">{{ t('financeGovernance.zatca.environment.responsibility.providerTitle') }}</span> {{ t('financeGovernance.zatca.environment.responsibility.provider') }}</p>
        <UCheckbox v-model="acknowledged" :label="t('financeGovernance.zatca.environment.responsibility.acknowledge')" :disabled="!hydrated || isPending || confirming" data-testid="finance-zatca-acknowledge" />
      </div>
      <div v-if="testDocumentsCount > 0" class="grid gap-2 rounded-inner border border-default p-3 text-sm" data-testid="finance-zatca-test-documents">
        <p data-testid="finance-zatca-test-documents-count">{{ t('financeGovernance.zatca.environment.testDocuments.count', { count: testDocumentsCount }, testDocumentsCount) }}</p>
        <UCheckbox v-model="testDocumentsAcknowledged" :label="t('financeGovernance.zatca.environment.testDocuments.acknowledge', { count: testDocumentsCount }, testDocumentsCount)" :disabled="!hydrated || isPending || confirming" data-testid="finance-zatca-test-documents-acknowledge" />
      </div>
      <UAlert v-if="failure" color="error" variant="subtle" :title="branchFailure ? t('financeGovernance.zatca.environment.fix.branch', { name: branchFailure.name }) : zatcaErrorMessage(failure, t)" data-testid="finance-zatca-mode-error">
        <template v-if="branchFailure || link" #description>
          <p v-if="branchFailure">{{ t(`financeGovernance.zatca.environment.fix.${branchFailure.correction}`) }}</p>
          <NuxtLink v-else-if="link" :to="link.to" class="text-primary hover:underline">{{ t(link.labelKey) }}</NuxtLink>
        </template>
      </UAlert>
      <SharedInlineConfirm
        v-if="confirming && target"
        color="warning"
        :title="t('financeGovernance.zatca.environment.confirmTitle', { mode: t(`financeGovernance.zatca.environment.modes.${target}`) })"
        :description="t(target === 'prod' ? 'financeGovernance.zatca.environment.confirmProd' : 'financeGovernance.zatca.environment.confirmReset')"
        :confirm-label="t('financeGovernance.zatca.environment.confirm')"
        :pending="isPending"
        :disabled="!hydrated"
        @confirm="submit"
        @cancel="confirming = false"
      />
      <div v-else class="flex flex-wrap items-center gap-2">
        <UButton type="submit" color="primary" icon="i-lucide-check" :disabled="!hydrated || !request" :label="t('financeGovernance.zatca.environment.review')" data-testid="finance-zatca-mode-review" />
        <UButton type="button" color="neutral" variant="ghost" :disabled="!hydrated" :label="t('financeGovernance.zatca.onboard.cancel')" @click="close" />
      </div>
    </form>
  </SharedRecordSection>
</template>
