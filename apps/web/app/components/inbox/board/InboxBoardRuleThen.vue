<script setup lang="ts">
import type { InboxChannelKind, InboxRule } from '@liwan/contracts'
import InboxAutoContentEditor from '@/components/inbox/InboxAutoContentEditor.vue'
import InboxTagCreate from '@/components/inbox/InboxTagCreate.vue'
import type { RuleDraft, TwilioAutoContentOptions } from '@/composables/inbox/inboxAutomation'
import { useInboxTeamEnabled, useInboxTeamWritable } from '@/composables/inbox/inboxFeatures'
import { PRIORITIES } from '@/composables/inbox/inboxPresentation'
import { inboxModuleOpen } from '@/composables/inbox/inboxBoardNodes'
import { useInboxAgents, useInboxTags } from '@/composables/inbox/useInbox'
import { useInboxBoardGate } from '@/composables/inbox/useInboxBoardGate'
import { useInboxDepartments } from '@/composables/inbox/useInboxSettings'

// What a rule does with the conversation: replies, moves it to a team, assigns it, tags it, sets its priority or resolves
// it. At least one of them is needed.
const draft = defineModel<RuleDraft>({ required: true })
const props = defineProps<{
  /** The stored rule, for the names and the reply that the draft no longer has. */
  rule?: InboxRule
  kind: InboxChannelKind
  /** The limits of a channel that runs on Twilio. */
  twilio?: TwilioAutoContentOptions
  disabled: boolean
  /** The server's message by the field it refused. */
  errors: Readonly<Record<string, string>>
}>()
const emit = defineEmits<{ openTeam: [teamId: number] }>()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const teamReadable = useInboxTeamEnabled()
const teamWritable = useInboxTeamWritable()
const departments = useInboxDepartments()
const tags = useInboxTags()
const agents = useInboxAgents()

const NONE = 'none'
// A stored rule keeps showing its team, read only, while the team module is not writable.
const showsTeam = computed(() => teamWritable.value || (!!props.rule && (teamReadable.value || !!props.rule.department)))
const teamItems = computed(() => {
  const listed = departments.data.value?.items ?? []
  const stored = props.rule?.department
  // The stored team stays named when the list is not available.
  const unlisted = stored && !listed.some(({ id }) => id === stored.id) ? [stored] : []
  return [{ value: NONE, label: t('inbox.automation.rules.noChange') }, ...[...listed, ...unlisted].map(({ id, name }) => ({ value: String(id), label: name }))]
})
/** The chosen team, when the board has its settings: a switched-off module keeps the list readable and draws no team. */
const { features } = useInboxBoardGate()
const openableTeam = computed(() => (inboxModuleOpen(features, 'inbox.team') ? departments.data.value?.items.find(({ id }) => id === draft.value.departmentId) : undefined))
const priorityItems = computed(() => [{ value: NONE, label: t('inbox.automation.rules.noChange') }, ...PRIORITIES.map(value => ({ value, label: t(`inbox.priorities.${value}`) }))])
const tagItems = computed(() => tags.data.value?.items ?? [])
// The stored product reply of a TikTok rule is not shown as text: say why the reply is empty.
const productReplyDropped = computed(() => props.kind === 'tiktok' && !!props.rule?.reply && 'commerce' in props.rule.reply && draft.value.reply.mode === 'text' && !draft.value.reply.body.trim())
</script>

<template>
  <div class="flex flex-col gap-4">
    <label class="flex items-center gap-3 text-sm font-medium text-highlighted">
      <USwitch v-model="draft.replyEnabled" :disabled="props.disabled" data-testid="inbox-rule-reply-enabled" />{{ t('inbox.automation.rules.replyAction') }}
    </label>
    <template v-if="draft.replyEnabled">
      <UAlert v-if="productReplyDropped" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :description="t('inbox.automation.rules.productReplyDropped')" data-testid="inbox-rule-product-reply-dropped" />
      <fieldset class="min-w-0" :disabled="props.disabled" data-testid="inbox-rule-reply">
        <InboxAutoContentEditor v-model="draft.reply" :label="t('inbox.automation.rules.replyAction')" :channel-id="draft.channelId" :kind="props.kind" :twilio="draft.active ? props.twilio : undefined" />
      </fieldset>
      <UAlert v-if="draft.reply.mode === 'commerce' && !draft.channelId" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :description="t('inbox.catalog.picker.allChannelsWarning')" data-testid="inbox-rule-commerce-warning" />
    </template>
    <p v-if="props.errors.reply" class="text-sm text-error" role="alert">{{ props.errors.reply }}</p>
    <div v-if="showsTeam" class="flex flex-col items-start gap-1.5">
      <UFormField class="w-full" :label="t('inbox.automation.rules.department')" :error="props.errors.department_id">
        <USelect :model-value="draft.departmentId ? String(draft.departmentId) : NONE" :items="teamItems" class="w-full" :disabled="props.disabled || !teamWritable" data-testid="inbox-rule-department" @update:model-value="draft.departmentId = $event === NONE ? null : Number($event)" />
      </UFormField>
      <UButton v-if="openableTeam" type="button" color="neutral" variant="link" size="sm" class="p-0 underline" :disabled="!hydrated" :label="t('inboxBoard.rule.openTeam', { name: openableTeam.name })" data-testid="inbox-rule-team-settings" @click="emit('openTeam', openableTeam.id)" />
    </div>
    <UFormField :label="t('inbox.automation.rules.assignee')" :error="props.errors.assignee_id">
      <SharedPersonPicker v-model="draft.assigneeId" value-key="user_id" :options="agents.data.value?.items ?? []" :known="props.rule?.assignee ? [props.rule.assignee] : []" :placeholder="t('inbox.automation.rules.noChange')" :disabled="props.disabled" :aria-label="t('inbox.automation.rules.assignee')" data-testid="inbox-rule-assignee" />
    </UFormField>
    <div class="flex flex-col gap-2">
      <UFormField :label="t('inbox.automation.rules.tags')" :error="props.errors.tag_ids">
        <USelectMenu v-model="draft.tagIds" multiple value-key="id" label-key="name" :items="tagItems" class="w-full" :disabled="props.disabled" :placeholder="t('inbox.automation.rules.noChange')" :aria-label="t('inbox.automation.rules.tags')" data-testid="inbox-rule-tags" />
      </UFormField>
      <InboxTagCreate v-if="can('inbox.settings.manage')" :placeholder="t('inboxBoard.rule.newTag')" :disabled="props.disabled" @created="draft.tagIds = [...draft.tagIds, $event.id]" />
    </div>
    <UFormField :label="t('inbox.automation.rules.priority')" :error="props.errors.priority">
      <USelect :model-value="draft.priority ?? NONE" :items="priorityItems" class="w-full" :disabled="props.disabled" data-testid="inbox-rule-priority" @update:model-value="draft.priority = PRIORITIES.find(value => value === $event) ?? null" />
    </UFormField>
    <div class="flex flex-col gap-1.5">
      <label class="flex items-center gap-3 text-sm font-medium text-highlighted">
        <USwitch v-model="draft.resolve" :disabled="props.disabled" data-testid="inbox-rule-resolve" />{{ t('inbox.automation.rules.resolveAction') }}
      </label>
      <p v-if="props.errors.resolve" class="text-sm text-error" role="alert">{{ props.errors.resolve }}</p>
    </div>
  </div>
</template>
