<script setup lang="ts">
import type { ActionStep } from '@liwan/ui/app/composables/useActionSteps'
import type SharedActionModal from '@liwan/ui/app/components/shared/layout/ActionModal.vue'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import ReconcileModelEditor from '@/components/finance/records/ReconcileModelEditor.vue'
import ReconcileModelsSection from '@/components/finance/records/ReconcileModelsSection.vue'

type ReconcileModelStep = 'conditions' | 'lines'

const LIST_PATH = '/settings/apps/finance/reconcile-models'
const { t } = useI18n()
const { can } = useAccess()
const route = useRoute()
const router = useRouter()
const canRead = computed(() => can('finance.bank.read'))
const canManage = computed(() => can('finance.bank.manage'))
const backTo = computed(() => safeReturnTo(route.query.returnTo, LIST_PATH, [LIST_PATH]))
const step = ref<ReconcileModelStep>('conditions')
const modalRef = ref<InstanceType<typeof SharedActionModal> | null>(null)
const formRef = ref<InstanceType<typeof ReconcileModelEditor> | null>(null)

const modalStep = computed<string>({
  get: () => step.value,
  set: (next) => {
    if (next === 'conditions' || next === 'lines') step.value = next
  },
})

const steps = computed<ActionStep[]>(() => [
  {
    id: 'conditions',
    title: t('financeRecords.reconcileModels.form.conditionsTitle'),
    icon: 'i-lucide-filter',
    validate: () => formRef.value?.validateStep('conditions') ?? true,
  },
  {
    id: 'lines',
    title: t('financeRecords.reconcileModels.form.linesTitle'),
    icon: 'i-lucide-book-open',
    validate: () => formRef.value?.validateStep('lines') ?? true,
  },
])

function onErrorStep(target: ReconcileModelStep) {
  modalRef.value?.clearError()
  modalRef.value?.jumpToStep(target, { markAsError: true })
}
</script>

<template>
  <SharedListPage :title="t('financeRecords.reconcileModels.title')" hide-header>
    <ReconcileModelsSection v-if="canRead" background />
  </SharedListPage>
  <SharedActionModal
    ref="modalRef"
    v-model:step="modalStep"
    :title="t('financeRecords.reconcileModels.new')"
    :back-to="backTo"
    size="xl"
    :steps="canManage ? steps : undefined"
    :pending="formRef?.isPending"
  >
    <ReconcileModelEditor
      v-if="canManage"
      ref="formRef"
      :active-step="step"
      @next="modalRef?.next()"
      @prev="modalRef?.prev()"
      @error-step="onErrorStep"
      @done="router.replace(backTo)"
      @cancel="router.push(backTo)"
    />
    <SharedForbiddenState v-else :description="t('financeRecords.forbidden')" />
  </SharedActionModal>
</template>
