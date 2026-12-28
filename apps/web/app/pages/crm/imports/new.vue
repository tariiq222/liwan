<script setup lang="ts">
import type { ActionStep } from '@liwan/ui/app/composables/useActionSteps'
import type SharedActionModal from '@liwan/ui/app/components/shared/layout/ActionModal.vue'
import CrmImportBatchList from '@/components/crm/imports/CrmImportBatchList.vue'
import CrmImportFlow from '@/components/crm/imports/CrmImportFlow.vue'

type CrmImportStep = 'upload' | 'mapping' | 'preview'

const { t } = useI18n()
const { can } = useAccess()
const IMPORTS_PATH = '/crm/imports'
const canImport = computed(() => can('crm.leads.import'))
const step = ref<CrmImportStep>('upload')
const modalRef = ref<InstanceType<typeof SharedActionModal> | null>(null)
const flowRef = ref<InstanceType<typeof CrmImportFlow> | null>(null)

const modalStep = computed<string>({
  get: () => step.value,
  set: (next) => {
    if (next === 'upload' || next === 'mapping' || next === 'preview') step.value = next
  },
})

const steps = computed<ActionStep[]>(() => [
  {
    id: 'upload',
    title: t('crm.imports.flow.steps.upload'),
    icon: 'i-lucide-upload',
    status: flowRef.value?.errorStep === 'upload' ? 'error' : undefined,
  },
  {
    id: 'mapping',
    title: t('crm.imports.flow.steps.mapping'),
    icon: 'i-lucide-columns-3',
    status: flowRef.value?.errorStep === 'mapping' ? 'error' : undefined,
  },
  {
    id: 'preview',
    title: t('crm.imports.flow.steps.preview'),
    icon: 'i-lucide-eye',
    status: flowRef.value?.errorStep === 'preview' ? 'error' : undefined,
  },
])
</script>

<template>
  <SharedListPage :title="t('crm.imports.title')" hide-header>
    <CrmImportBatchList background />
  </SharedListPage>
  <SharedActionModal
    ref="modalRef"
    v-model:step="modalStep"
    size="xl"
    :title="t('crm.imports.flow.title')"
    :back-to="IMPORTS_PATH"
    :steps="canImport ? steps : undefined"
    :pending="Boolean(flowRef?.busy)"
  >
    <CrmImportFlow
      v-if="canImport"
      ref="flowRef"
      v-model:step="step"
      :cancel-to="IMPORTS_PATH"
      @preview-invalidated="modalRef?.reset('mapping')"
    />
    <SharedForbiddenState v-else />
  </SharedActionModal>
</template>
