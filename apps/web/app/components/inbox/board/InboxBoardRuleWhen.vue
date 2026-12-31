<script setup lang="ts">
import type { InboxChannelKind, InboxRule } from '@liwan/contracts'
import InboxFlowPicker from '@/components/inbox/InboxFlowPicker.vue'
import { RULE_HOURS, TEXT_MATCH_KINDS, flowInputFields, ruleMatchKinds, type RuleDraft } from '@/composables/inbox/inboxAutomation'
import { useInboxFlowsEnabled, useInboxFlowsOpen } from '@/composables/inbox/inboxFeatures'
import { useInboxCatalogOpen } from '@/composables/inbox/useInboxCatalog'
import { useInboxFlow } from '@/composables/inbox/useInboxFlows'

// When a rule runs: the customer's words, the option they chose or the form they sent, optionally only inside or outside
// working hours.
const draft = defineModel<RuleDraft>({ required: true })
const props = defineProps<{
  /** The stored rule, which names a form that can no longer be listed. */
  rule?: InboxRule
  kind: InboxChannelKind
  disabled: boolean
  /** The server's message by the field it refused. */
  errors: Readonly<Record<string, string>>
}>()
const { t } = useI18n()
const flowsReadable = useInboxFlowsEnabled()
const flowsOpen = useInboxFlowsOpen()
const catalogOpen = useInboxCatalogOpen()

const isText = computed(() => TEXT_MATCH_KINDS.includes(draft.value.matchKind))
// The cart match belongs to the catalog module and the form match to the forms module; a stored rule keeps its kind.
const matchItems = computed(() => ruleMatchKinds(props.kind)
  .filter(value => value === draft.value.matchKind || (value !== 'order' || catalogOpen.value) && (value !== 'flow' || flowsOpen.value))
  .map(value => ({ value, label: t(`inbox.automation.rules.match.${value}`) })))
const hoursItems = computed(() => RULE_HOURS.map(value => ({ value, label: t(`inbox.automation.rules.hours.${value}`) })))

const ANY_ANSWER = '__any__'
const flow = useInboxFlow(() => (flowsReadable.value && draft.value.matchKind === 'flow' ? draft.value.flowId : null))
const inputFields = computed(() => flowInputFields(flow.data.value))
const field = computed(() => inputFields.value.find(({ key }) => key === draft.value.flowFieldKey) ?? null)
/** The offered choices, with the stored one kept when the form no longer has it or is not loaded. */
function withStored(items: { value: string; label: string }[], stored: string | null) {
  return stored && !items.some(({ value }) => value === stored) ? [...items, { value: stored, label: stored }] : items
}
const fieldItems = computed(() => [
  { value: ANY_ANSWER, label: t('inbox.automation.rules.flowFieldAny') },
  ...withStored(inputFields.value.map(({ key, label }) => ({ value: key, label })), draft.value.flowFieldKey),
])
const answerItems = computed(() => {
  if (field.value && 'options' in field.value) return withStored(field.value.options.map(({ key, title }) => ({ value: key, label: title })), draft.value.flowAnswerValue)
  if (field.value?.kind !== 'opt_in') return null
  return [{ value: 'true', label: t('inbox.automation.rules.flowOptInYes') }, { value: 'false', label: t('inbox.automation.rules.flowOptInNo') }]
})

function pickFlow(flowId: number | null) {
  Object.assign(draft.value, { flowId, flowFieldKey: null, flowAnswerValue: '' })
}
function pickField(value: string) {
  Object.assign(draft.value, { flowFieldKey: value === ANY_ANSWER ? null : value, flowAnswerValue: '' })
}
</script>

<template>
  <div class="flex flex-col gap-4">
    <UFormField :label="t('inbox.automation.rules.matchLabel')" :error="props.errors.match_kind">
      <USelect v-model="draft.matchKind" :items="matchItems" class="w-full" :disabled="props.disabled" data-testid="inbox-rule-match" />
    </UFormField>
    <UFormField v-if="isText" :label="t('inbox.automation.rules.keywords')" :description="t('inbox.automation.rules.keywordsHint')" required :error="props.errors.keywords">
      <UInputTags v-model="draft.keywords" class="w-full" :disabled="props.disabled" :max-length="128" :aria-label="t('inbox.automation.rules.keywords')" data-testid="inbox-rule-keywords" />
    </UFormField>
    <UFormField v-else-if="draft.matchKind === 'option'" :label="t('inbox.automation.rules.optionId')" :description="t('inbox.automation.rules.optionIdHint')" required :error="props.errors.option_id">
      <UInput v-model="draft.optionId" class="w-full" dir="ltr" maxlength="200" placeholder="btn_1" :disabled="props.disabled" data-testid="inbox-rule-option" />
    </UFormField>
    <template v-else-if="draft.matchKind === 'flow'">
      <UFormField :label="t('inbox.automation.rules.flow')" :description="t('inbox.automation.rules.flowHint')" required :error="props.errors.flow_id">
        <InboxFlowPicker v-if="flowsOpen" :model-value="draft.flowId" :channel-id="draft.channelId" :known="props.rule?.flow?.id === draft.flowId ? props.rule?.flow : null" :disabled="props.disabled" :invalid="!!props.errors.flow_id" data-testid="inbox-rule-flow" @update:model-value="pickFlow" />
        <!-- While the forms module is off no other form can be chosen: a stored rule names its own. -->
        <p v-else class="text-sm text-highlighted" data-testid="inbox-rule-flow-name">{{ draft.flowId === null ? '—' : props.rule?.flow?.name }}</p>
      </UFormField>
      <template v-if="draft.flowId !== null && (inputFields.length > 0 || draft.flowFieldKey !== null)">
        <UFormField :label="t('inbox.automation.rules.flowField')" :description="t('inbox.automation.rules.flowFieldHint')" :error="props.errors.flow_field_key">
          <USelect :model-value="draft.flowFieldKey ?? ANY_ANSWER" :items="fieldItems" class="w-full" :disabled="props.disabled" data-testid="inbox-rule-flow-field" @update:model-value="pickField($event)" />
        </UFormField>
        <UFormField v-if="draft.flowFieldKey !== null" :label="t('inbox.automation.rules.flowAnswer')" required :error="props.errors.flow_answer_value">
          <USelect v-if="answerItems" :model-value="draft.flowAnswerValue || undefined" :items="answerItems" :placeholder="t('inbox.automation.rules.flowAnswerPlaceholder')" class="w-full" :disabled="props.disabled" data-testid="inbox-rule-flow-answer" @update:model-value="draft.flowAnswerValue = $event" />
          <SharedDateField v-else-if="field?.kind === 'date'" :model-value="draft.flowAnswerValue || null" :disabled="props.disabled" :aria-label="t('inbox.automation.rules.flowAnswer')" data-testid="inbox-rule-flow-answer" @update:model-value="draft.flowAnswerValue = $event ?? ''" />
          <UInput v-else v-model="draft.flowAnswerValue" class="w-full" maxlength="200" :disabled="props.disabled" data-testid="inbox-rule-flow-answer" />
        </UFormField>
      </template>
    </template>
    <UFormField :label="t('inbox.automation.rules.hoursLabel')" :error="props.errors.hours">
      <USelect v-model="draft.hours" :items="hoursItems" class="w-full" :disabled="props.disabled" data-testid="inbox-rule-hours" />
    </UFormField>
  </div>
</template>
