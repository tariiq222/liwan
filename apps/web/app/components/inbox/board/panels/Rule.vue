<script setup lang="ts">
import InboxBoardPanelFrame from '@/components/inbox/board/InboxBoardPanelFrame.vue'
import InboxBoardRuleAfter from '@/components/inbox/board/InboxBoardRuleAfter.vue'
import InboxBoardRuleThen from '@/components/inbox/board/InboxBoardRuleThen.vue'
import InboxBoardRuleWhen from '@/components/inbox/board/InboxBoardRuleWhen.vue'
import { emptyRuleDraft, fitRuleDraft, ruleProblem, ruleToDraft, ruleWrite, ruleWriteCandidate } from '@/composables/inbox/inboxAutomation'
import { RULE_PARTS, draftAfterOf, ruleIdOfUnit, ruleUnitId, rulesOfChannel, teamStop, unitOfStop } from '@/composables/inbox/inboxBoardNodes'
import { stepOrder } from '@/composables/inbox/inboxBoardOrder'
import { openChannels } from '@/composables/inbox/useInboxBoardChannels'
import { useInboxTeamWritable } from '@/composables/inbox/inboxFeatures'
import { useAddInboxRule, useDeleteInboxRule, useInboxAutomationChannels, useInboxRules, useReorderInboxRules, useSaveInboxRule } from '@/composables/inbox/useInboxAutomation'
import { hasFeature } from '@/modules/registry'

/*
 * A rule as one draft and one Save, whichever of its three parts is open: when it runs, what it does and what comes
 * after. The contract decides what is complete, and the server checks the rest. The open part of a stored rule is in the
 * address; a new one has no address of its own until it is saved, so its part is kept here.
 */
type RulePart = typeof RULE_PARTS[number]

defineOptions({ inheritAttrs: false })
const props = defineProps<{ stop: string; channelId: number | null; readonly: boolean }>()
const emit = defineEmits<{
  'update:dirty': [dirty: boolean]
  'close': []
  'select': [stop: string]
  /** A new rule has a step of its own now, on this channel or, for null, on any. */
  'saved': [stop: string, channelId: number | null]
}>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const route = useRoute()
const { me } = useMe()

const rules = useInboxRules()
const listed = computed(() => rules.data.value?.items ?? [])
const ruleId = computed(() => ruleIdOfUnit(unitOfStop(props.stop)))
const rule = computed(() => listed.value.find(({ id }) => id === ruleId.value))
const stopOf = (id: number, part: RulePart) => `${ruleUnitId(id)}.${part}`

/* The open part. */
const draftPart = ref<RulePart>('when')
const part = computed(() => (ruleId.value === null ? draftPart.value : RULE_PARTS.find(name => props.stop === stopOf(ruleId.value!, name)) ?? 'when'))
const partItems = computed(() => RULE_PARTS.map(value => ({ value, label: t(`inboxBoard.rule.parts.${value}`), testId: `inbox-rule-part-${value}` })))
function openPart(value: string) {
  const next = RULE_PARTS.find(name => name === value)
  if (!next) return
  if (ruleId.value === null) draftPart.value = next
  else emit('select', stopOf(ruleId.value, next))
}

/* The draft. */
const channels = useInboxAutomationChannels()
const draft = ref(emptyRuleDraft())
const channel = computed(() => channels.data.value?.items.find(({ id }) => id === draft.value.channelId))
const kind = computed(() => channel.value?.kind ?? 'whatsapp')
const twilio = computed(() => (channel.value?.provider === 'twilio' ? { hasMeta: channel.value.has_meta === true } : undefined))
/** What an edit changes: the write, and the reply as typed, which the write leaves out until it is complete. */
const state = computed(() => JSON.stringify([ruleWriteCandidate(draft.value), draft.value.replyEnabled && draft.value.reply]))
const initial = ref('')
const dirty = computed(() => !props.readonly && state.value !== initial.value)
const settle = () => { initial.value = state.value }
/** What the server said of the last Save of this draft. */
const refusal = ref<{ field?: string; message: string } | null>(null)
/** Counts the drafts, so that the fields of an earlier one never write into the next. */
const revision = ref(0)
function reset() {
  draft.value = rule.value ? ruleToDraft(rule.value) : emptyRuleDraft()
  fitRuleDraft(draft.value, kind.value)
  settle()
  refusal.value = null
  revision.value += 1
}
reset()
watch(dirty, value => emit('update:dirty', value), { flush: 'sync' })
// The kind is known once the channels load, or changes with the chosen channel. Fitting a stored rule to it is not an edit.
watch(kind, (value) => {
  const untouched = !dirty.value
  fitRuleDraft(draft.value, value)
  if (untouched) settle()
}, { flush: 'sync' })
// Somebody else's change, or the server's answer to this Save, shows at once unless it would overwrite an edit.
watch(() => rule.value && JSON.stringify(ruleToDraft(rule.value)), (stored) => { if (stored && !dirty.value) reset() })

const ANY = 'any'
const channelItems = computed(() => {
  // A rule on any other channel would be saved out of the board's reach.
  const offered = openChannels((key, write = false) => hasFeature(me.value, key, write), channels.data.value?.items ?? [])
  const stored = rule.value?.channel
  // The stored channel stays the choice of its rule when it is not offered.
  const unlisted = stored && !offered.some(({ id }) => id === stored.id) ? [stored] : []
  return [{ value: ANY, label: t('inbox.automation.rules.anyChannel') }, ...[...offered, ...unlisted].map(({ id, name }) => ({ value: String(id), label: name }))]
})
function pickChannel(value: string) {
  // A form belongs to one channel.
  Object.assign(draft.value, { channelId: value === ANY ? null : Number(value), flowId: null, flowFieldKey: null, flowAnswerValue: '' })
  draft.value.reply.interactive.flowId = null
}

/* Saving. */
const errors = computed<Record<string, string>>(() => (refusal.value?.field ? { [refusal.value.field]: refusal.value.message } : {}))
const PART_FIELDS: Record<RulePart, readonly string[]> = {
  when: ['hours', 'match_kind', 'keywords', 'option_id', 'flow_id', 'flow_field_key', 'flow_answer_value'],
  then: ['reply', 'department_id', 'assignee_id', 'tag_ids', 'priority', 'resolve'],
  after: ['stop'],
}
const HEADER_FIELDS = ['name', 'active', 'channel_id']
const partOfField = (field: string | undefined) => RULE_PARTS.find(name => field && PART_FIELDS[name].includes(field))
/** A refusal that no field here can show. */
const generalError = computed(() => {
  const field = refusal.value?.field
  return field && (HEADER_FIELDS.includes(field) || partOfField(field)) ? undefined : refusal.value?.message
})

const teamWritable = useInboxTeamWritable()
const { mutateAsync: save, isPending: saving } = useSaveInboxRule(settle)
const { mutateAsync: add, isPending: adding } = useAddInboxRule()
const { mutateAsync: remove, isPending: removing } = useDeleteInboxRule(settle)
const { mutate: reorder, isPending: moving } = useReorderInboxRules()
const pending = computed(() => saving.value || adding.value || removing.value)
const off = computed(() => !hydrated.value || pending.value || props.readonly)
const problem = computed(() => ruleProblem(draft.value, twilio.value, kind.value))
const messageOf = (error: unknown) => (error instanceof Error ? error.message : t('errors.generic'))

async function submit() {
  const body = ruleWrite(draft.value, twilio.value, kind.value)
  if (off.value || !body) return
  refusal.value = null
  try {
    if (ruleId.value === null) {
      const added = await add({ body, after: draftAfterOf(route.query) ?? null })
      settle()
      if (added.refusal) toast.add({ title: t('inboxBoard.rule.notPlaced'), description: messageOf(added.refusal), color: 'warning' })
      else toast.add({ title: t('inbox.settings.saved'), color: 'success' })
      emit('saved', stopOf(added.rule.id, part.value), added.rule.channel?.id ?? null)
      return
    }
    // Without the team module an edit leaves the stored team alone.
    const { department_id: _department, ...rest } = body
    await save({ id: ruleId.value, body: teamWritable.value ? body : rest })
    toast.add({ title: t('inbox.settings.saved'), color: 'success' })
  } catch (error) {
    const field = (error as { field?: string }).field
    refusal.value = { field, message: messageOf(error) }
    toast.add({ title: refusal.value.message, color: 'error' })
    const refused = partOfField(field)
    if (refused && refused !== part.value) openPart(refused)
  }
}

function cancel() {
  reset()
  emit('close')
}

/* The order and deleting. */
const orderAfter = (step: -1 | 1) => (ruleId.value === null
  ? null
  : stepOrder(listed.value.map(({ id }) => id), rulesOfChannel(listed.value, props.channelId).map(({ id }) => id), ruleId.value, step))
const moves = computed(() => ([
  { step: -1, icon: 'i-lucide-arrow-up', label: 'inbox.automation.rules.moveUp', testId: 'inbox-rule-up' },
  { step: 1, icon: 'i-lucide-arrow-down', label: 'inbox.automation.rules.moveDown', testId: 'inbox-rule-down' },
] as const).map(move => ({ ...move, order: orderAfter(move.step) })))
function move(order: number[]) {
  reorder(order, { onError: error => toast.add({ title: t('inboxBoard.reorderFailed'), description: messageOf(error), color: 'error' }) })
}

const deleting = ref(false)
async function confirmDelete() {
  if (off.value || ruleId.value === null) return
  try {
    await remove(ruleId.value)
    emit('close')
  } catch (error) {
    toast.add({ title: messageOf(error), color: 'error' })
  }
}
</script>

<template>
  <InboxBoardPanelFrame
    :title="rule?.name ?? t('inboxBoard.units.new.title')"
    :readonly="props.readonly"
    :dirty="dirty"
    :pending="pending"
    :can-save="problem === null"
    @save="submit"
    @cancel="cancel"
    @close="emit('close')"
  >
    <template #header>
      <UAlert v-if="generalError" role="alert" color="error" variant="subtle" :description="generalError" data-testid="inbox-rule-error" />
      <UFormField :label="t('inbox.settings.name')" required :error="errors.name">
        <UInput v-model="draft.name" class="w-full" maxlength="128" :disabled="off" data-testid="inbox-rule-name" />
      </UFormField>
      <UFormField :label="t('inbox.automation.rules.channel')" :error="errors.channel_id">
        <USelect :model-value="draft.channelId ? String(draft.channelId) : ANY" :items="channelItems" class="w-full" :disabled="off" data-testid="inbox-rule-channel" @update:model-value="pickChannel" />
      </UFormField>
      <label class="flex items-center gap-3 text-sm font-medium text-highlighted">
        <USwitch v-model="draft.active" :disabled="off" data-testid="inbox-rule-active" />{{ t('inbox.automation.rules.active') }}
      </label>
      <p v-if="errors.active" class="text-sm text-error" role="alert">{{ errors.active }}</p>
      <SharedSegmentedControl block :model-value="part" :items="partItems" :label="t('inboxBoard.rule.partsLabel')" data-testid="inbox-rule-parts" @update:model-value="openPart" />
    </template>

    <!-- The parts stay mounted: a change of the channel reaches the fields of the closed ones too. -->
    <div :key="revision">
      <InboxBoardRuleWhen v-show="part === 'when'" v-model="draft" :rule="rule" :kind="kind" :disabled="off" :errors="errors" data-testid="inbox-rule-when" />
      <InboxBoardRuleThen v-show="part === 'then'" v-model="draft" :rule="rule" :kind="kind" :twilio="twilio" :disabled="off" :errors="errors" data-testid="inbox-rule-then" @open-team="emit('select', teamStop($event))" />
      <InboxBoardRuleAfter v-show="part === 'after'" v-model="draft" :disabled="off" :errors="errors" data-testid="inbox-rule-after" />
    </div>
    <div v-if="problem && !props.readonly" class="text-xs text-muted" role="status" data-testid="inbox-rule-problem">
      <UButton v-if="problem.part && problem.part !== part" type="button" color="neutral" variant="link" size="xs" class="p-0 text-start underline" :label="t(problem.message)" data-testid="inbox-rule-problem-open" @click="openPart(problem.part)" />
      <template v-else>{{ t(problem.message) }}</template>
    </div>
    <SharedInlineConfirm
      v-if="deleting && rule"
      :title="t('inbox.automation.rules.deleteTitle', { name: rule.name })"
      :description="t('inbox.automation.rules.deleteDescription')"
      :confirm-label="t('inbox.settings.delete')"
      :pending="removing"
      @confirm="confirmDelete"
      @cancel="deleting = false"
    />

    <template v-if="rule" #footer-start>
      <UButton
        v-for="item in moves"
        :key="item.step"
        type="button"
        color="neutral"
        variant="ghost"
        size="sm"
        square
        :icon="item.icon"
        :disabled="off || moving || !item.order"
        :aria-label="t(item.label, { name: rule.name })"
        :data-testid="item.testId"
        @click="move(item.order!)"
      />
      <UButton type="button" color="error" variant="ghost" size="sm" square icon="i-lucide-trash-2" :disabled="off" :aria-label="t('inbox.settings.remove', { name: rule.name })" data-testid="inbox-rule-delete" @click="deleting = true" />
    </template>
  </InboxBoardPanelFrame>
</template>
