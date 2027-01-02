<script setup lang="ts">
import type { ActionStep } from '@liwan/ui/app/composables/useActionSteps'
import type SharedActionModal from '@liwan/ui/app/components/shared/layout/ActionModal.vue'
import TelephonyLineForm from '@/components/telephony/TelephonyLineForm.vue'

// Add a telephony line: the route-backed stepped create panel over the telephony settings page.
type LineStep = 'basics' | 'connection' | 'numbers' | 'outbound'

const BACK_TO = '/settings/apps/telephony#lines'
const { t } = useI18n()
const { can } = useAccess()
const canManage = computed(() => can('telephony.manage'))
const step = ref<LineStep>('basics')
const modalRef = ref<InstanceType<typeof SharedActionModal> | null>(null)
const formRef = ref<InstanceType<typeof TelephonyLineForm> | null>(null)

const modalStep = computed<string>({
  get: () => step.value,
  set: (next) => {
    if (next === 'basics' || next === 'connection' || next === 'numbers' || next === 'outbound') step.value = next
  },
})

const steps = computed<ActionStep[]>(() => [
  {
    id: 'basics',
    title: t('telephony.settings.lineBasicsTitle'),
    icon: 'i-lucide-phone',
    validate: () => formRef.value?.validateStep('basics') ?? true,
  },
  {
    id: 'connection',
    title: t('telephony.settings.lineConnectionTitle'),
    icon: 'i-lucide-plug',
    validate: () => formRef.value?.validateStep('connection') ?? true,
  },
  {
    id: 'numbers',
    title: t('telephony.settings.lineNumbersTitle'),
    icon: 'i-lucide-hash',
    validate: () => formRef.value?.validateStep('numbers') ?? true,
  },
  {
    id: 'outbound',
    title: t('telephony.settings.lineOutboundTitle'),
    icon: 'i-lucide-phone-outgoing',
    validate: () => formRef.value?.validateStep('outbound') ?? true,
  },
])

function onErrorStep(target: LineStep) {
  modalRef.value?.clearError()
  modalRef.value?.jumpToStep(target, { markAsError: true })
}

function onSaved() {
  void navigateTo(BACK_TO, { replace: true })
}
</script>

<template>
  <SharedActionModal
    ref="modalRef"
    v-model:step="modalStep"
    size="xl"
    :title="t('telephony.settings.lineAddTitle')"
    :description="t('telephony.settings.lineAddHint')"
    :back-to="BACK_TO"
    :steps="canManage ? steps : undefined"
    :pending="formRef?.isPending"
  >
    <TelephonyLineForm
      v-if="canManage"
      ref="formRef"
      :back-to="BACK_TO"
      :active-step="step"
      @next="modalRef?.next()"
      @prev="modalRef?.prev()"
      @error-step="onErrorStep"
      @saved="onSaved"
    />
    <SharedForbiddenState v-else :description="t('errors.forbidden')" />
  </SharedActionModal>
</template>
