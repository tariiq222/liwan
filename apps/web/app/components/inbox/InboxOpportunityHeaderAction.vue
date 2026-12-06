<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import { inboxOpportunityErrorMessage } from '@/composables/inbox/inboxOpportunityErrors'
import { useConversationOpportunity, useCreateConversationOpportunity, useInboxOpportunityAccess } from '@/composables/useInboxOpportunity'

// Header shortcut for the CRM opportunity linked to this conversation: opens the linked opportunity in one click,
// or offers a compact menu to create a new opportunity from the contact or jump to the info panel to link an existing one.
const props = defineProps<{ conversationId: number; contactPhone: string | null; canReply: boolean; infoTo: RouteLocationRaw }>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const router = useRouter()
const access = useInboxOpportunityAccess()
const current = useConversationOpportunity(() => props.conversationId, access.read)
const create = useCreateConversationOpportunity()
const refused = computed(() => (current.error.value as { status?: number } | null)?.status === 403)
const canWrite = computed(() => access.write.value && props.canReply)
const showCreate = computed(() => !!props.contactPhone && (canWrite.value || (props.canReply && access.create.value)))
const opportunity = computed(() => current.data.value?.opportunity ?? null)
const hidden = computed(() => current.data.value?.hidden === true)
const locked = computed(() => !hydrated.value || create.isPending.value)
const visible = computed(() => access.read.value && !refused.value && current.isSuccess.value && !hidden.value && (!!opportunity.value || showCreate.value || canWrite.value))

async function createFromContact() {
  const conversationId = props.conversationId
  try {
    await create.mutateAsync(conversationId)
    if (conversationId === props.conversationId) toast.add({ title: t('inbox.opportunity.created'), color: 'success' })
  } catch (error) {
    if (conversationId !== props.conversationId) return
    toast.add({ title: inboxOpportunityErrorMessage(error, t), color: 'error' })
    const reason = (error as { details?: { reason?: string } } | null)?.details?.reason
    if (reason === 'duplicate_phone') void router.push(props.infoTo)
  }
}

const menuItems = computed(() => {
  const items: Array<{ label: string; icon: string; disabled?: boolean; onSelect?: () => void; to?: RouteLocationRaw }> = []
  if (showCreate.value) {
    items.push({
      label: t('inbox.opportunity.create'),
      icon: 'i-lucide-plus',
      disabled: locked.value || !access.create.value,
      onSelect: () => { void createFromContact() },
    })
  }
  if (canWrite.value) {
    items.push({
      label: t('inbox.opportunity.link'),
      icon: 'i-lucide-link',
      to: props.infoTo,
    })
  }
  return [items]
})
</script>

<template>
  <template v-if="visible">
    <UTooltip v-if="opportunity" :text="`${t('inbox.opportunity.open')} · ${opportunity.contact_name}`">
      <UButton
        size="sm"
        square
        color="primary"
        variant="soft"
        icon="i-lucide-handshake"
        :to="`/crm/opportunities/${opportunity.id}`"
        :aria-label="t('inbox.opportunity.open')"
        data-testid="inbox-header-opportunity-open"
      />
    </UTooltip>
    <UDropdownMenu v-else :items="menuItems" :content="{ align: 'end' }">
      <UTooltip :text="t('inbox.opportunity.title')">
        <UButton
          type="button"
          size="sm"
          square
          color="neutral"
          variant="ghost"
          icon="i-lucide-handshake"
          :loading="create.isPending.value"
          :disabled="locked"
          :aria-label="t('inbox.opportunity.title')"
          data-testid="inbox-header-opportunity-menu"
        />
      </UTooltip>
    </UDropdownMenu>
  </template>
</template>
