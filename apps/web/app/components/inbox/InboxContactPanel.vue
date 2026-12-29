<script setup lang="ts">
import type { CustomerLink, InboxConversationDetail, InboxConversationPatch } from '@liwan/contracts'
import type { Ref } from 'vue'
import InboxOpportunityCard from '@/components/inbox/InboxOpportunityCard.vue'
import InboxTicketsCard from '@/components/inbox/InboxTicketsCard.vue'
import CustomerLinkBlock from '@/components/customers/CustomerLinkBlock.vue'
import InboxFlowSubmissionsSection from '@/components/inbox/InboxFlowSubmissionsSection.vue'
import InboxContactMarketing from '@/components/inbox/campaigns/InboxContactMarketing.vue'
import { useInboxCampaignsEnabled } from '@/composables/inbox/useInboxCampaigns'
import { useCustomerConflict } from '@/composables/customers/useCustomerConflict'
import { isCustomerAlreadyLinked } from '@/composables/customers/customerErrors'
import { useInboxAgents, useInboxContact, useLinkInboxContactCustomer, usePatchInboxContact, useInboxTags } from '@/composables/inbox/useInbox'
import { useInboxConversationSave } from '@/composables/inbox/useInboxConversationSave'
import { useInboxDepartments } from '@/composables/inbox/useInboxSettings'
import { isWhatsAppChannel } from '@/composables/inbox/inboxChannelKind'
import { inboxAgentOptionName } from '@/composables/inbox/inboxAgents'
import { inboxContactName } from '@/composables/inbox/inboxContactName'
import { useInboxFlowsEnabled, useInboxTeamEnabled, useInboxTeamWritable, useInboxWritable } from '@/composables/inbox/inboxFeatures'
import { CONVERSATION_STATES, PRIORITIES } from '@/composables/inbox/inboxPresentation'

// The contact and the conversation controls. Assignment and department need the assign capability (`can_assign`), the
// rest need the reply capability (`can_reply`); a control the user may not use is shown disabled with its current value.
const props = defineProps<{ conversation: InboxConversationDetail }>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const { me } = useMe()
const { can } = useAccess()
const campaignsOn = useInboxCampaignsEnabled()
const flowsOn = useInboxFlowsEnabled()
const teamReadable = useInboxTeamEnabled()
const teamWritable = useInboxTeamWritable()
const writable = useInboxWritable()
// The server takes a marketing write from whoever may reply or manages campaigns.
const canWriteMarketing = computed(() => writable.value && (props.conversation.can_reply || can('inbox.campaigns.manage')))
const { save, patching } = useInboxConversationSave(() => props.conversation)
const { mutate: patchContact, isPending: savingContact } = usePatchInboxContact(() => props.conversation.contact.id)
const contactId = computed(() => props.conversation.contact.id)
const contactDetail = useInboxContact(contactId)
const { mutateAsync: linkContact, isPending: linking } = useLinkInboxContactCustomer(contactId)
const departments = useInboxDepartments()
const tags = useInboxTags()
const agents = useInboxAgents(() => props.conversation.can_assign)
const lockedReply = computed(() => !hydrated.value || patching.value || !props.conversation.can_reply)
const lockedAssign = computed(() => !hydrated.value || patching.value || !props.conversation.can_assign)

const stateItems = computed(() => CONVERSATION_STATES.map(value => ({ value, label: t(`inbox.states.${value}`) })))
const priorityItems = computed(() => PRIORITIES.map(value => ({ value, label: t(`inbox.priorities.${value}`) })))
const NONE = 'none'
const departmentItems = computed(() => [
  { value: NONE, label: t('inbox.panel.noDepartment') },
  ...(departments.data.value?.items ?? []).map(department => ({ value: String(department.id), label: department.name })),
  // The current department stays selectable when the list is not available to this user.
  ...(props.conversation.department && !(departments.data.value?.items ?? []).some(item => item.id === props.conversation.department!.id)
    ? [{ value: String(props.conversation.department.id), label: props.conversation.department.name }]
    : []),
])
const tagItems = computed(() => tags.data.value?.items ?? props.conversation.tags)
const tagIds = computed(() => props.conversation.tags.map(tag => tag.id))
// An agent who is not available now carries the reason next to the name; assigning them by hand stays allowed.
const agentOptions = computed(() => (agents.data.value?.items ?? []).map(agent => ({ id: agent.id, name: inboxAgentOptionName(agent, t) })))
const assigneeIds = computed(() => props.conversation.assignee ? [props.conversation.assignee.id] : [])

function assign(value: number | number[] | null) {
  const next = Array.isArray(value) ? (value[0] ?? null) : value
  if (next !== (props.conversation.assignee?.id ?? null)) save({ assignee_id: next })
}

// The customer the contact is linked to. Linking asks for a customer made from the contact's data; customers that share
// its phone are offered first (never a silent merge). Only a replier links, and an erased contact cannot be linked.
const conflict = useCustomerConflict()
const linkError = ref('')
function linkMessage(error: unknown) {
  if (isCustomerAlreadyLinked(error)) return t('inbox.panel.customerAlreadyLinked')
  return (error as { status?: number } | null)?.status === 403 ? t('errors.forbidden') : t('errors.generic')
}
async function linkCustomer(choice: CustomerLink) {
  linkError.value = ''
  try {
    await linkContact(choice)
    conflict.clear()
  } catch (error) {
    if (conflict.offer(error, linkCustomer)) return
    conflict.clear()
    linkError.value = linkMessage(error)
  }
}
// The server hides the customer from a viewer who may not pick customers (`customer: null`); such a viewer who cannot link
// either has nothing to see here, so the section is left out instead of claiming the contact has no customer.
const canLinkCustomer = computed(() => props.conversation.can_reply && !erased.value)
const showCustomer = computed(() => Boolean(contactDetail.data.value) && (Boolean(contactDetail.data.value?.customer) || canLinkCustomer.value))
const onLink = (choice: CustomerLink) => (conflict.candidates.value ? conflict.choose(choice) : linkCustomer(choice))

// The contact's name and email are edited together and saved once.
// An erased contact shows its translated name and cannot be edited.
const erased = computed(() => props.conversation.contact.erased)
const contactName = computed(() => inboxContactName(props.conversation.contact, t))
const lockedContact = computed(() => lockedReply.value || savingContact.value || erased.value)
const name = ref(contactName.value)
const email = ref(props.conversation.contact.email ?? '')
// A refresh of the same conversation keeps what the agent is typing: a field follows the server only while it still holds
// the previous server value, or once a save made the server value equal to what was typed.
const serverEmail = computed(() => props.conversation.contact.email ?? '')
function followServer(field: Ref<string>, next: string, previous: string) {
  if (field.value === previous || field.value.trim() === next) field.value = next
}
watch([contactName, serverEmail], ([nextName, nextEmail], [previousName, previousEmail]) => {
  followServer(name, nextName, previousName)
  followServer(email, nextEmail, previousEmail)
})
const contactDirty = computed(() => name.value.trim() !== contactName.value || email.value.trim() !== serverEmail.value)
function saveContact() {
  if (erased.value || !contactDirty.value || !name.value.trim()) return
  patchContact(
    { name: name.value.trim(), email: email.value.trim() || null },
    { onError: e => toast.add({ title: e instanceof Error ? e.message : t('errors.generic'), color: 'error' }) },
  )
}
</script>

<template>
  <div class="flex flex-col gap-4 p-4" data-testid="inbox-contact-panel">
    <SharedRecordSection variant="panel" :title="t('inbox.panel.conversation')">
      <div class="flex flex-col gap-3">
        <UFormField :label="t('inbox.panel.assignee')" :description="props.conversation.can_assign || !writable ? undefined : t('inbox.panel.assignDenied')">
          <SharedPersonPicker
            :model-value="props.conversation.assignee?.id ?? null"
            value-key="user_id"
            :known="assigneeIds.length ? [props.conversation.assignee!] : []"
            :options="agentOptions"
            :placeholder="t('inbox.unassigned')"
            :disabled="lockedAssign"
            :aria-label="t('inbox.panel.assignee')"
            @update:model-value="assign"
          />
          <div v-if="props.conversation.can_assign" class="mt-1.5 flex flex-wrap gap-2">
            <UButton
              v-if="me && props.conversation.can_reply && props.conversation.assignee?.id !== me.id"
              type="button" size="xs" color="neutral" variant="outline"
              :disabled="lockedAssign" :label="t('inbox.panel.assignToMe')"
              @click="save({ assignee_id: me.id })"
            />
            <UButton
              v-if="props.conversation.assignee"
              type="button" size="xs" color="neutral" variant="ghost"
              :disabled="lockedAssign" :label="t('inbox.panel.unassign')"
              @click="save({ assignee_id: null })"
            />
          </div>
        </UFormField>
        <UFormField v-if="teamReadable || props.conversation.department" :label="t('inbox.panel.department')">
          <USelect
            :model-value="props.conversation.department ? String(props.conversation.department.id) : NONE"
            :items="departmentItems"
            class="w-full"
            :disabled="lockedAssign || !teamWritable"
            data-testid="inbox-contact-department"
            @update:model-value="save({ department_id: $event === NONE ? null : Number($event) })"
          />
        </UFormField>
        <UFormField :label="t('inbox.panel.state')">
          <USelect :model-value="props.conversation.state" :items="stateItems" class="w-full" :disabled="lockedReply" @update:model-value="save({ state: $event as InboxConversationPatch['state'] })" />
        </UFormField>
        <UFormField :label="t('inbox.panel.priority')">
          <USelect :model-value="props.conversation.priority" :items="priorityItems" class="w-full" :disabled="lockedReply" @update:model-value="save({ priority: $event as InboxConversationPatch['priority'] })" />
        </UFormField>
        <UFormField :label="t('inbox.panel.tags')">
          <USelectMenu
            :model-value="tagIds"
            multiple
            value-key="id"
            label-key="name"
            :items="tagItems"
            class="w-full"
            :placeholder="t('inbox.panel.noTags')"
            :disabled="lockedReply"
            @update:model-value="save({ tag_ids: $event as number[] })"
          />
        </UFormField>
      </div>
    </SharedRecordSection>

    <InboxOpportunityCard :conversation-id="props.conversation.id" :contact-phone="props.conversation.contact.phone" :can-reply="props.conversation.can_reply" />

    <SharedRecordSection variant="panel" :title="t('inbox.panel.contact')">
      <SharedUnsavedChanges :dirty="contactDirty && !savingContact && !erased" guard-route-updates />
      <form class="liwan-form" @submit.prevent="saveContact">
        <UFormField :label="t('inbox.panel.name')">
          <UInput v-model="name" class="w-full" :disabled="lockedContact" />
        </UFormField>
        <dl class="divide-y divide-default">
          <SharedPropertyRow :label="t('inbox.panel.phone')"><a v-if="props.conversation.contact.phone" :href="`tel:${props.conversation.contact.phone}`" class="hover:underline"><bdi dir="ltr" class="whitespace-nowrap tabular-nums">{{ props.conversation.contact.phone }}</bdi></a></SharedPropertyRow>
          <SharedPropertyRow :label="t('inbox.panel.channel')" :value="props.conversation.channel.name" />
        </dl>
        <UFormField :label="t('inbox.panel.email')">
          <UInput v-model="email" type="email" class="w-full" dir="ltr" :disabled="lockedContact" />
        </UFormField>
        <p v-if="erased" class="text-sm text-muted" data-testid="inbox-contact-erased">{{ t('inbox.panel.contactErased') }}</p>
        <UButton v-if="props.conversation.can_reply && !erased" type="submit" color="neutral" variant="outline" class="self-start" :disabled="!hydrated || !contactDirty || !name.trim()" :loading="savingContact" :label="t('inbox.panel.saveContact')" />
      </form>
    </SharedRecordSection>

    <SharedRecordSection v-if="showCustomer" variant="panel" :title="t('customers.link.title')">
      <CustomerLinkBlock
        :customer="contactDetail.data.value?.customer ?? null"
        :can-link="canLinkCustomer"
        :can-open="can('customers.read')"
        :candidates="conflict.candidates.value"
        :pending="linking"
        :error="linkError"
        @link="onLink"
        @dismiss="conflict.clear()"
      />
    </SharedRecordSection>

    <InboxTicketsCard :conversation-id="props.conversation.id" />

    <InboxContactMarketing v-if="campaignsOn" :contact-id="props.conversation.contact.id" :can-write="canWriteMarketing" />

    <InboxFlowSubmissionsSection v-if="flowsOn && isWhatsAppChannel(props.conversation.channel.kind)" :conversation-id="props.conversation.id" />
  </div>
</template>
