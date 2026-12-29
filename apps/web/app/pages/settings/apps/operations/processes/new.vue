<script setup lang="ts">
import type { ActionStep } from '@liwan/ui/app/composables/useActionSteps'
import type SharedActionModal from '@liwan/ui/app/components/shared/layout/ActionModal.vue'
import { owningListBack } from '@/utils/recordListOrigin'
import ProcessList from '@/components/operations/ProcessList.vue'
import ProcessForm from '@/components/operations/ProcessForm.vue'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'
import { useOperationProcessMutation } from '@/composables/operations/useOperations'
import type { OperationProcessBody } from '@liwan/contracts'

type ProcessStep = 'details' | 'stages'

const route = useRoute()
const router = useRouter()
const sourcePaths = useRecordListPaths(['/settings/apps/operations/processes'])
const { t } = useI18n()
const { can } = useAccess()
const { locked: supportLocked, reason: supportReason } = useApprovalSettingsLock()
const backTo = computed(() => router.resolve(owningListBack(route.query, sourcePaths.value, route.hash)).fullPath)
const canManage = computed(() => can('operations.processes.manage'))
const mutation = useOperationProcessMutation()
const step = ref<ProcessStep>('details')
const modalRef = ref<InstanceType<typeof SharedActionModal> | null>(null)
const formRef = ref<InstanceType<typeof ProcessForm> | null>(null)

const modalStep = computed<string>({
  get: () => step.value,
  set: (next) => {
    if (next === 'details' || next === 'stages') step.value = next
  },
})

const steps = computed<ActionStep[]>(() => [
  {
    id: 'details',
    title: t('operations.processInformation'),
    icon: 'i-lucide-file-text',
    validate: () => formRef.value?.validateStep('details') ?? true,
  },
  {
    id: 'stages',
    title: t('operations.stages'),
    icon: 'i-lucide-list-ordered',
    validate: () => formRef.value?.validateStep('stages') ?? true,
  },
])

function onErrorStep(target: ProcessStep) {
  modalRef.value?.clearError()
  modalRef.value?.jumpToStep(target, { markAsError: true })
}

function save(body: OperationProcessBody) { return mutation.mutateAsync({ action: 'create', body }) }
</script>
<template>
  <SharedListPage :title="t('operations.nav.processes')" hide-header><ProcessList background /></SharedListPage>
  <SharedActionModal
    ref="modalRef"
    v-model:step="modalStep"
    :title="t('operations.newProcess')"
    :back-to="backTo"
    :steps="canManage ? steps : undefined"
    :pending="formRef?.isPending"
  >
    <UAlert v-if="supportReason" color="info" variant="subtle" icon="i-lucide-info" :title="supportReason" />
    <ProcessForm
      v-if="canManage"
      ref="formRef"
      :disabled="supportLocked"
      :back-to="backTo"
      :save="save"
      :active-step="step"
      @next="modalRef?.next()"
      @prev="modalRef?.prev()"
      @error-step="onErrorStep"
      @saved="process => navigateTo({ path: `/settings/apps/operations/processes/${process.id}`, query: { returnTo: backTo } }, { replace: true })"
    />
    <SharedForbiddenState v-else :description="t('operations.errors.forbidden')" />
  </SharedActionModal>
</template>
