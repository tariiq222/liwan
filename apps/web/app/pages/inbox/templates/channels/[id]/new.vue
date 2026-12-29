<script setup lang="ts">
import type { ActionStep } from '@liwan/ui/app/composables/useActionSteps'
import type SharedActionModal from '@liwan/ui/app/components/shared/layout/ActionModal.vue'
import InboxTemplateForm from '@/components/inbox/InboxTemplateForm.vue'
import InboxTemplateList from '@/components/inbox/InboxTemplateList.vue'
import { useInboxChannelRef } from '@/composables/inbox/useInboxSettings'
import { templatesRoute } from '@/composables/inbox/inboxTemplate'

// Create a template: the route-backed stepped create panel over the channel's templates list. Meta reviews it after it is saved.
type TemplateStep = 'identity' | 'content' | 'extras'

const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const canManage = computed(() => can('inbox.templates.manage'))
const id = computed(() => {
  const value = Number(route.params.id)
  return Number.isSafeInteger(value) && value > 0 ? value : null
})
const channel = useInboxChannelRef(id)
const twilio = computed(() => channel.data.value?.provider === 'twilio')
const backTo = computed(() => templatesRoute(id.value ?? 0, route.query))
const savedTo = (templateId: number) => templatesRoute(id.value ?? 0, route.query, `/${templateId}`)

const step = ref<TemplateStep>('identity')
const modalRef = ref<InstanceType<typeof SharedActionModal> | null>(null)
const formRef = ref<InstanceType<typeof InboxTemplateForm> | null>(null)

const modalStep = computed<string>({
  get: () => step.value,
  set: (next) => {
    if (next === 'identity' || next === 'content' || next === 'extras') step.value = next
  },
})

const isAuthentication = computed(() => !twilio.value && formRef.value?.draft.category === 'authentication')
const showSteps = computed(() => canManage.value && Boolean(channel.data.value))

const steps = computed<ActionStep[]>(() => {
  const list: ActionStep[] = [
    {
      id: 'identity',
      title: t('inbox.templates.form.identity'),
      icon: 'i-lucide-tag',
      validate: () => formRef.value?.validateStep('identity') ?? true,
    },
    {
      id: 'content',
      title: t(isAuthentication.value ? 'inbox.templates.auth.title' : 'inbox.templates.form.messageStepTitle'),
      icon: isAuthentication.value ? 'i-lucide-shield-check' : 'i-lucide-message-square-text',
      validate: () => formRef.value?.validateStep('content') ?? true,
    },
  ]
  if (!twilio.value && !isAuthentication.value) {
    list.push({
      id: 'extras',
      title: t('inbox.templates.form.extrasStepTitle'),
      icon: 'i-lucide-mouse-pointer-click',
      optional: true,
      validate: () => formRef.value?.validateStep('extras') ?? true,
    })
  }
  return list
})

function onErrorStep(target: TemplateStep) {
  modalRef.value?.clearError()
  modalRef.value?.jumpToStep(target, { markAsError: true })
}
</script>

<template>
  <template v-if="id">
    <SharedRecordPage :title="t('inbox.templates.title')" hide-header><InboxTemplateList :channel-id="id" /></SharedRecordPage>
    <SharedActionModal
      ref="modalRef"
      v-model:step="modalStep"
      size="xl"
      :title="t('inbox.templates.create')"
      :description="t(twilio ? 'inbox.settings.channels.twilio.templateCreateHint' : 'inbox.templates.createHint')"
      :back-to="backTo"
      :steps="showSteps ? steps : undefined"
      :pending="formRef?.isPending"
    >
      <SharedForbiddenState v-if="!canManage" />
      <SharedLoadingSkeleton v-else-if="channel.isPending.value" />
      <SharedPageState v-else-if="channel.error.value" :error="channel.error.value" @retry="channel.refetch()" />
      <InboxTemplateForm
        v-else-if="channel.data.value"
        ref="formRef"
        :channel-id="id"
        :back-to="backTo"
        :twilio="twilio"
        side-by-side
        :active-step="step"
        @next="modalRef?.next()"
        @prev="modalRef?.prev()"
        @error-step="onErrorStep"
        @saved="template => navigateTo(savedTo(template.id), { replace: true })"
      />
    </SharedActionModal>
  </template>
  <SharedNotFoundState v-else />
</template>
