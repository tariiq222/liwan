<script setup lang="ts">
import type { ActionStep } from '@liwan/ui/app/composables/useActionSteps'
import type SharedActionModal from '@liwan/ui/app/components/shared/layout/ActionModal.vue'
import BankStatementForm from '@/components/finance/bank/BankStatementForm.vue'
import BankImportForm from '@/components/finance/bank/BankImportForm.vue'
import BankStatementList from '@/components/finance/bank/BankStatementList.vue'
import { useBankCreatePage } from '@/components/finance/bank/useBankCreatePage'

type BankStatementStep = 'details' | 'lines'

const { t } = useI18n()
const page = useBankCreatePage()
const step = ref<BankStatementStep>('details')
const modalRef = ref<InstanceType<typeof SharedActionModal> | null>(null)
const statementFormRef = ref<InstanceType<typeof BankStatementForm> | null>(null)
const importFormRef = ref<InstanceType<typeof BankImportForm> | null>(null)

const modalStep = computed<string>({
  get: () => step.value,
  set: (next) => {
    if (next === 'details' || next === 'lines') step.value = next
  },
})

const statementSteps = computed<ActionStep[]>(() => [
  {
    id: 'details',
    title: t('financeBank.form.details'),
    icon: 'i-lucide-landmark',
    validate: () => statementFormRef.value?.validateStep('details') ?? true,
  },
  {
    id: 'lines',
    title: t('financeBank.form.lines'),
    icon: 'i-lucide-list',
    validate: () => statementFormRef.value?.validateStep('lines') ?? true,
  },
])

function onErrorStep(target: BankStatementStep) {
  modalRef.value?.clearError()
  modalRef.value?.jumpToStep(target, { markAsError: true })
}
</script>

<template>
  <SharedListPage v-bind="page.list.header">
    <template v-if="page.list.allowed" #kpis>
      <SharedKpiStrip v-if="page.list.kpis.shown && !page.list.kpis.error" :tiles="page.list.kpis.tiles" :loading="page.list.kpis.loading" :label="page.list.kpis.label" data-testid="finance-bank-kpis" />
    </template>
    <BankStatementList background />
  </SharedListPage>
  <SharedActionModal
    ref="modalRef"
    v-model:step="modalStep"
    size="xl"
    :title="page.title"
    :back-to="page.backTo"
    :steps="page.allowed && !page.importing ? statementSteps : undefined"
    :pending="page.importing ? importFormRef?.isPending : statementFormRef?.isPending"
  >
    <BankImportForm v-if="page.allowed && page.importing" ref="importFormRef" :back-to="page.backTo" @saved="page.saved" />
    <BankStatementForm
      v-else-if="page.allowed"
      ref="statementFormRef"
      :back-to="page.backTo"
      :active-step="step"
      @next="modalRef?.next()"
      @prev="modalRef?.prev()"
      @error-step="onErrorStep"
      @saved="page.saved"
    />
    <SharedForbiddenState v-else :description="t('financeBank.forbidden')" />
  </SharedActionModal>
</template>
