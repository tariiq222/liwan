<script setup lang="ts">
import type { ActionStep } from '@liwan/ui/app/composables/useActionSteps'
import type SharedActionModal from '@liwan/ui/app/components/shared/layout/ActionModal.vue'
import InboxRuleForm from '@/components/inbox/InboxRuleForm.vue'
import InboxRulesSection from '@/components/inbox/InboxRulesSection.vue'
import InboxRuleTester from '@/components/inbox/InboxRuleTester.vue'

// Create a rule: the route-backed stepped action modal over the rules list.
type RuleStep = 'when' | 'then' | 'after'

const { t } = useI18n()
const { can } = useAccess()
const backTo = '/inbox/rules'
const canManage = computed(() => can('inbox.automation.manage'))
const step = ref<RuleStep>('when')
const modalRef = ref<InstanceType<typeof SharedActionModal> | null>(null)
const formRef = ref<InstanceType<typeof InboxRuleForm> | null>(null)

const modalStep = computed<string>({
  get: () => step.value,
  set: (next) => {
    if (next === 'when' || next === 'then' || next === 'after') step.value = next
  },
})

const steps = computed<ActionStep[]>(() => [
  {
    id: 'when',
    title: t('inbox.automation.flow.stepWhen'),
    icon: 'i-lucide-filter',
    validate: () => formRef.value?.validateStep('when') ?? true,
  },
  {
    id: 'then',
    title: t('inbox.automation.flow.stepThen'),
    icon: 'i-lucide-zap',
    validate: () => formRef.value?.validateStep('then') ?? true,
  },
  {
    id: 'after',
    title: t('inbox.automation.flow.stepAfter'),
    icon: 'i-lucide-flag',
    validate: () => formRef.value?.validateStep('after') ?? true,
  },
])

function onErrorStep(target: RuleStep) {
  modalRef.value?.clearError()
  modalRef.value?.jumpToStep(target, { markAsError: true })
}
</script>

<template>
  <SharedRecordPage :title="t('inbox.automation.rules.title')" hide-header>
    <div v-if="canManage" class="flex flex-col gap-(--liwan-gap-card)">
      <InboxRulesSection />
      <InboxRuleTester />
    </div>
  </SharedRecordPage>
  <SharedActionModal
    ref="modalRef"
    v-model:step="modalStep"
    size="lg"
    :title="t('inbox.automation.rules.create')"
    :description="t('inbox.automation.rules.createHint')"
    :back-to="backTo"
    :steps="canManage ? steps : undefined"
    :pending="formRef?.isPending"
  >
    <InboxRuleForm
      v-if="canManage"
      ref="formRef"
      :back-to="backTo"
      :active-step="step"
      @next="modalRef?.next()"
      @prev="modalRef?.prev()"
      @error-step="onErrorStep"
      @saved="navigateTo({ path: backTo }, { replace: true })"
    />
    <SharedForbiddenState v-else />
  </SharedActionModal>
</template>
