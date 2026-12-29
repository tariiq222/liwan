<script setup lang="ts">
import type { ActionStep } from '@liwan/ui/app/composables/useActionSteps'
import type SharedActionModal from '@liwan/ui/app/components/shared/layout/ActionModal.vue'
import InboxChannelOffNotice from '@/components/inbox/InboxChannelOffNotice.vue'
import InboxCampaignForm from '@/components/inbox/campaigns/InboxCampaignForm.vue'
import InboxCampaignList from '@/components/inbox/campaigns/InboxCampaignList.vue'

// Create a campaign: the route-backed stepped create panel over the campaigns list. The list filters stay in the address.
type CampaignStep = 'basics' | 'content' | 'schedule'

const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const canManage = computed(() => can('inbox.campaigns.manage'))
const backTo = computed(() => ({ path: '/inbox/campaigns', query: route.query }))
const step = ref<CampaignStep>('basics')
const modalRef = ref<InstanceType<typeof SharedActionModal> | null>(null)
const formRef = ref<InstanceType<typeof InboxCampaignForm> | null>(null)

const modalStep = computed<string>({
  get: () => step.value,
  set: (next) => {
    if (next === 'basics' || next === 'content' || next === 'schedule') step.value = next
  },
})

const steps = computed<ActionStep[]>(() => [
  {
    id: 'basics',
    title: t('inbox.campaigns.form.messageTitle'),
    icon: 'i-lucide-megaphone',
    validate: () => formRef.value?.validateStep('basics') ?? true,
  },
  {
    id: 'content',
    title: t('inbox.campaigns.form.contentStepTitle'),
    icon: 'i-lucide-file-text',
    validate: () => formRef.value?.validateStep('content') ?? true,
  },
  {
    id: 'schedule',
    title: t('inbox.campaigns.form.sendTitle'),
    icon: 'i-lucide-calendar-clock',
    validate: () => formRef.value?.validateStep('schedule') ?? true,
  },
])

function onErrorStep(target: CampaignStep) {
  modalRef.value?.clearError()
  modalRef.value?.jumpToStep(target, { markAsError: true })
}
</script>

<template>
  <SharedListPage :title="t('inbox.campaigns.title')" hide-header>
    <InboxCampaignList />
  </SharedListPage>
  <SharedActionModal
    ref="modalRef"
    v-model:step="modalStep"
    size="xl"
    :title="t('inbox.campaigns.new')"
    :description="t('inbox.campaigns.newHint')"
    :back-to="backTo"
    :steps="canManage ? steps : undefined"
    :pending="formRef?.isPending"
  >
    <InboxChannelOffNotice kind="whatsapp" :description="t('inbox.channelOff.campaigns')" />
    <InboxCampaignForm
      v-if="canManage"
      ref="formRef"
      :back-to="backTo"
      :active-step="step"
      @next="modalRef?.next()"
      @prev="modalRef?.prev()"
      @error-step="onErrorStep"
      @saved="navigateTo(`/inbox/campaigns/${$event.id}`, { replace: true })"
    />
    <SharedForbiddenState v-else />
  </SharedActionModal>
</template>
