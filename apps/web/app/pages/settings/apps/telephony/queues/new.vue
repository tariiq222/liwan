<script setup lang="ts">
import type { ActionStep } from '@liwan/ui/app/composables/useActionSteps'
import type SharedActionModal from '@liwan/ui/app/components/shared/layout/ActionModal.vue'
import { hasFeature } from '@/modules/registry'
import TelephonyQueueForm from '@/components/telephony/TelephonyQueueForm.vue'

// Add a call queue: the route-backed stepped create panel over the telephony settings page.
type QueueStep = 'basics' | 'members' | 'waiting' | 'fallback'

const BACK_TO = '/settings/apps/telephony#queues'
const { t } = useI18n()
const { can } = useAccess()
const { me } = useMe()
const callbackAvailable = computed(() => hasFeature(me.value, 'telephony.ivr', true))
const canManage = computed(() => can('telephony.manage'))
const step = ref<QueueStep>('basics')
const modalRef = ref<InstanceType<typeof SharedActionModal> | null>(null)
const formRef = ref<InstanceType<typeof TelephonyQueueForm> | null>(null)

const modalStep = computed<string>({
  get: () => step.value,
  set: (next) => {
    if (next === 'basics' || next === 'members' || next === 'waiting' || next === 'fallback') step.value = next
  },
})

const steps = computed<ActionStep[]>(() => [
  {
    id: 'basics',
    title: t('telephony.queue.basicsTitle'),
    icon: 'i-lucide-list-ordered',
    validate: () => formRef.value?.validateStep('basics') ?? true,
  },
  {
    id: 'members',
    title: t('telephony.queue.membersTitle'),
    icon: 'i-lucide-users',
    validate: () => formRef.value?.validateStep('members') ?? true,
  },
  {
    id: 'waiting',
    title: t('telephony.queue.waitingTitle'),
    icon: 'i-lucide-clock',
    validate: () => formRef.value?.validateStep('waiting') ?? true,
  },
  {
    id: 'fallback',
    title: t('telephony.queue.stepFallback'),
    icon: 'i-lucide-phone-forwarded',
    validate: () => formRef.value?.validateStep('fallback') ?? true,
  },
])

function onErrorStep(target: QueueStep) {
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
    :title="t('telephony.queue.addTitle')"
    :description="t('telephony.queue.addHint')"
    :back-to="BACK_TO"
    :steps="canManage ? steps : undefined"
    :pending="formRef?.isPending"
  >
    <TelephonyQueueForm
      v-if="canManage"
      ref="formRef"
      :callback-available="callbackAvailable"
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
