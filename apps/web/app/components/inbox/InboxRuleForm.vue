<script setup lang="ts">
import type { InboxRule } from '@liwan/contracts'
import InboxAutoContentEditor from '@/components/inbox/InboxAutoContentEditor.vue'
import InboxFlowPicker from '@/components/inbox/InboxFlowPicker.vue'
import { RULE_HOURS, TEXT_MATCH_KINDS, buildAutoContent, emptyRuleDraft, fitRuleDraft, flowInputFields, ruleMatchKinds, ruleToDraft, ruleWrite, ruleWriteCandidate } from '@/composables/inbox/inboxAutomation'
import { PRIORITIES } from '@/composables/inbox/inboxPresentation'
import { useInboxAgents, useInboxTags } from '@/composables/inbox/useInbox'
import { useInboxAutomationChannels, useSaveInboxRule } from '@/composables/inbox/useInboxAutomation'
import { useInboxCatalogEnabled } from '@/composables/inbox/useInboxCatalog'
import { useInboxFlowsEnabled, useInboxTeamEnabled, useInboxTeamWritable } from '@/composables/inbox/inboxFeatures'
import { useInboxFlow } from '@/composables/inbox/useInboxFlows'
import { useInboxDepartments } from '@/composables/inbox/useInboxSettings'

// A rule: when a customer message matches (its words, or the option they chose from an interactive message, optionally
// only inside or outside working hours) the rule can reply, route the conversation, tag it, set its priority or
// resolve it. At least one action is required; the contract decides what is valid, and the server checks the rest.
type RuleStep = 'when' | 'then' | 'after'

const props = defineProps<{
  rule?: InboxRule
  backTo: string
  readonly?: boolean
  activeStep?: RuleStep
}>()
const emit = defineEmits<{
  saved: [rule: InboxRule]
  next: []
  prev: []
  'error-step': [step: RuleStep]
}>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const { mutateAsync: save, isPending } = useSaveInboxRule()
const flowsOn = useInboxFlowsEnabled()
const channels = useInboxAutomationChannels()
const departments = useInboxDepartments()
const teamReadable = useInboxTeamEnabled()
const teamWritable = useInboxTeamWritable()
// A stored rule keeps showing its department, read only, while the team module is not writable.
const showDepartment = computed(() => teamWritable.value || (!!props.rule && (teamReadable.value || !!props.rule.department)))
const tags = useInboxTags()
const agents = useInboxAgents()

const isStepped = computed(() => props.activeStep !== undefined)
const draft = reactive(props.rule ? ruleToDraft(props.rule) : emptyRuleDraft())
const draftState = computed(() => JSON.stringify(ruleWriteCandidate(draft)))
const initial = ref(draftState.value)
const dirty = computed(() => !props.readonly && !saved.value && draftState.value !== initial.value)
const saved = ref(false)
const attempted = ref(false)
const whenAttempted = ref(false)
const thenAttempted = ref(false)
const serverError = ref<{ field?: string; message: string } | null>(null)
const off = computed(() => !hydrated.value || isPending.value || props.readonly)
// Global rules run in their owning company. The picker also lists visible branches, so the server validates that scope.
const selectedChannel = computed(() => channels.data.value?.items.find(channel => channel.id === draft.channelId))
const channelKind = computed(() => selectedChannel.value?.kind ?? 'whatsapp')
const twilio = computed(() => {
  const selected = selectedChannel.value
  return selected?.provider === 'twilio' ? { hasMeta: selected.has_meta === true } : undefined
})
const write = computed(() => ruleWrite(draft, twilio.value, channelKind.value))
const replyContent = computed(() => (
  draft.replyEnabled
    ? buildAutoContent(draft.reply, channelKind.value, draft.active ? twilio.value : undefined)
    : null
))

const isText = computed(() => TEXT_MATCH_KINDS.includes(draft.matchKind))
const ANY = 'any'
const NONE = 'none'
const ANY_ANSWER = '__any__'
const selectedFlow = useInboxFlow(() => (flowsOn.value && draft.matchKind === 'flow' ? draft.flowId : null))
const inputFields = computed(() => flowInputFields(selectedFlow.data.value))
const selectedField = computed(() => inputFields.value.find(field => field.key === draft.flowFieldKey) ?? null)

watch(() => draft.channelId, (next, before) => {
  if (next === before) return
  draft.flowId = null
  draft.flowFieldKey = null
  draft.flowAnswerValue = ''
}, { flush: 'sync' })
// The channel's kind is known once the channels load, or changes with the chosen channel. Fitting a stored rule to its
// kind is not an edit: an untouched form stays unchanged.
watch(channelKind, (kind) => {
  const untouched = draftState.value === initial.value
  fitRuleDraft(draft, kind)
  if (untouched) initial.value = draftState.value
}, { immediate: true, flush: 'sync' })
watch(() => draft.flowId, (next, before) => {
  if (next === before) return
  draft.flowFieldKey = null
  draft.flowAnswerValue = ''
}, { flush: 'sync' })

const flowFieldItems = computed(() => {
  const listed = inputFields.value.map(field => ({ value: field.key, label: field.label }))
  if (draft.flowFieldKey && !listed.some(item => item.value === draft.flowFieldKey)) {
    listed.push({ value: draft.flowFieldKey, label: draft.flowFieldKey })
  }
  return [{ value: ANY_ANSWER, label: t('inbox.automation.rules.flowFieldAny') }, ...listed]
})
const flowOptionItems = computed(() => {
  if (!selectedField.value || !('options' in selectedField.value)) return []
  const listed = selectedField.value.options.map(option => ({ value: option.key, label: option.title }))
  if (draft.flowAnswerValue && !listed.some(item => item.value === draft.flowAnswerValue)) {
    listed.push({ value: draft.flowAnswerValue, label: draft.flowAnswerValue })
  }
  return listed
})
const optInItems = computed(() => [
  { value: 'true', label: t('inbox.automation.rules.flowOptInYes') },
  { value: 'false', label: t('inbox.automation.rules.flowOptInNo') },
])
function selectFlowField(value: string) {
  draft.flowFieldKey = value === ANY_ANSWER ? null : value
  draft.flowAnswerValue = ''
}

const channelItems = computed(() => [{ value: ANY, label: t('inbox.automation.rules.anyChannel') }, ...(channels.data.value?.items ?? []).map(item => ({ value: String(item.id), label: item.name }))])
const departmentItems = computed(() => {
  const listed = departments.data.value?.items ?? []
  const stored = props.rule?.department
  // The stored department stays named when the list is not available.
  const unlisted = stored && !listed.some(item => item.id === stored.id) ? [stored] : []
  return [{ value: NONE, label: t('inbox.automation.rules.noChange') }, ...[...listed, ...unlisted].map(item => ({ value: String(item.id), label: item.name }))]
})
const priorityItems = computed(() => [{ value: NONE, label: t('inbox.automation.rules.noChange') }, ...PRIORITIES.map(value => ({ value, label: t(`inbox.priorities.${value}`) }))])
const catalogOn = useInboxCatalogEnabled()
// The cart match belongs to the catalog feature and the form match to the forms feature; a stored rule keeps its kind.
const matchItems = computed(() => ruleMatchKinds(channelKind.value).filter(value => (value !== 'order' || catalogOn.value || draft.matchKind === 'order') && (value !== 'flow' || flowsOn.value || draft.matchKind === 'flow')).map(value => ({ value, label: t(`inbox.automation.rules.match.${value}`) })))
const hoursItems = computed(() => RULE_HOURS.map(value => ({ value, label: t(`inbox.automation.rules.hours.${value}`) })))
const tagItems = computed(() => tags.data.value?.items ?? [])

const showWhenErrors = computed(() => attempted.value || whenAttempted.value)
const showThenErrors = computed(() => attempted.value || thenAttempted.value)

const rawNameError = computed(() => (!draft.name.trim() ? t('inbox.settings.requiredName') : undefined))
const rawMatchError = computed(() => {
  if (isText.value && !draft.keywords.some(word => word.trim())) return t('inbox.automation.rules.keywordsRequired')
  if (draft.matchKind === 'option' && !draft.optionId.trim()) return t('inbox.automation.rules.optionRequired')
  if (draft.matchKind === 'flow' && draft.flowId === null) return t(draft.channelId === null ? 'inbox.automation.rules.flowNeedsChannel' : 'inbox.automation.rules.flowRequired')
  return undefined
})
const rawFlowAnswerError = computed(() => (
  draft.matchKind === 'flow' && draft.flowFieldKey !== null && !draft.flowAnswerValue.trim()
    ? t('inbox.automation.rules.flowAnswerRequired')
    : undefined
))
const hasAction = computed(() => draft.replyEnabled || draft.departmentId !== null || draft.assigneeId !== null || draft.tagIds.length > 0 || draft.priority !== null || draft.resolve)
const rawActionError = computed(() => (!hasAction.value ? t('inbox.automation.rules.actionRequired') : undefined))
const rawReplyError = computed(() => (
  draft.replyEnabled && replyContent.value === null
    ? t('inbox.automation.contentRequired')
    : undefined
))

const nameError = computed(() => (showWhenErrors.value ? rawNameError.value : undefined))
const matchError = computed(() => (showWhenErrors.value ? rawMatchError.value : undefined))
const flowAnswerError = computed(() => (showWhenErrors.value ? rawFlowAnswerError.value : undefined))
const replyError = computed(() => (showThenErrors.value ? rawReplyError.value : undefined))
// The stored product reply of a TikTok rule is not shown as text: say why the reply is empty.
const productReplyDropped = computed(() => channelKind.value === 'tiktok' && !!props.rule?.reply && 'commerce' in props.rule.reply && !draft.reply.body.trim() && draft.reply.mode === 'text')
const actionError = computed(() => (showThenErrors.value ? rawActionError.value : undefined))

const WHEN_SERVER_FIELDS = new Set(['name', 'active', 'channel_id', 'hours', 'match_kind', 'keywords', 'option_id', 'flow_id', 'flow_field_key', 'flow_answer_value'])
const THEN_SERVER_FIELDS = new Set(['reply', 'department_id', 'assignee_id', 'tag_ids', 'priority', 'resolve'])
const INLINE_SERVER_FIELDS = new Set(['name', 'active', 'channel_id', 'hours', 'match_kind', 'keywords', 'option_id', 'flow_id', 'flow_field_key', 'flow_answer_value', 'reply', 'department_id', 'assignee_id', 'tag_ids', 'priority', 'resolve'])

function stepForServerField(field: string | undefined): RuleStep | null {
  if (!field) return null
  if (WHEN_SERVER_FIELDS.has(field)) return 'when'
  if (THEN_SERVER_FIELDS.has(field)) return 'then'
  return null
}

const fieldError = (field: string) => (serverError.value?.field === field ? serverError.value.message : undefined)
const generalServerError = computed(() => (
  serverError.value && (!serverError.value.field || !INLINE_SERVER_FIELDS.has(serverError.value.field))
    ? serverError.value.message
    : undefined
))

function validateStep(target: RuleStep): boolean {
  if (target === 'when') {
    whenAttempted.value = true
    return !rawNameError.value && !rawMatchError.value && !rawFlowAnswerError.value
  }
  if (target === 'then') {
    thenAttempted.value = true
    return !rawActionError.value && !rawReplyError.value
  }
  if (!validateStep('when')) {
    emit('error-step', 'when')
    return false
  }
  if (!validateStep('then')) {
    emit('error-step', 'then')
    return false
  }
  return write.value !== null
}

async function submit() {
  attempted.value = true
  serverError.value = null
  if (off.value) return
  if (isStepped.value && !validateStep('after')) return
  const body = write.value
  if (!body || nameError.value || matchError.value) return
  // Without the team module an edit leaves the stored department alone; a create must still send the (empty) field.
  const { department_id, ...rest } = body
  try {
    const rule = await save({ id: props.rule?.id, body: teamWritable.value || !props.rule ? body : rest })
    saved.value = true
    toast.add({ title: t('inbox.settings.saved'), color: 'success' })
    emit('saved', rule)
  } catch (e) {
    const field = (e as { field?: string }).field
    serverError.value = { field, message: e instanceof Error ? e.message : t('errors.generic') }
    const targetStep = stepForServerField(field)
    if (targetStep) emit('error-step', targetStep)
    toast.add({ title: serverError.value.message, color: 'error' })
  }
}

function onFormSubmit() {
  if (off.value) return
  if (isStepped.value && props.activeStep !== 'after') {
    emit('next')
    return
  }
  return submit()
}

defineExpose({ validateStep, submit, isPending })
</script>

<template>
  <form class="liwan-form" novalidate data-testid="inbox-rule-form" @submit.prevent="onFormSubmit">
    <SharedUnsavedChanges :dirty="dirty" />
    <UAlert v-if="generalServerError" role="alert" color="error" variant="subtle" :description="generalServerError" data-testid="inbox-rule-error" />

    <div v-show="!isStepped || props.activeStep === 'when'" class="flex flex-col gap-(--liwan-gap-card)" data-testid="inbox-rule-step-when">
      <UFormField :label="t('inbox.settings.name')" required :error="nameError ?? fieldError('name')">
        <UInput v-model="draft.name" class="w-full" maxlength="128" :disabled="off" data-testid="inbox-rule-name" />
      </UFormField>
      <div class="flex flex-col gap-1.5">
        <label class="flex items-center gap-3 text-sm font-medium text-highlighted">
          <USwitch v-model="draft.active" :disabled="off" data-testid="inbox-rule-active" />{{ t('inbox.automation.rules.active') }}
        </label>
        <p v-if="fieldError('active')" class="text-sm text-error" role="alert" data-testid="inbox-rule-active-error">{{ fieldError('active') }}</p>
      </div>

      <SharedSubCard class="flex flex-col gap-3">
        <div class="flex items-center gap-2.5">
          <span v-if="!isStepped" class="flex size-6 shrink-0 items-center justify-center rounded-full bg-primary/10 text-xs font-semibold text-primary tabular-nums" aria-hidden="true">1</span>
          <h3 class="text-sm font-semibold text-highlighted">{{ t('inbox.automation.flow.stepWhen') }}</h3>
        </div>
        <div class="liwan-card-grid">
          <UFormField :label="t('inbox.automation.rules.channel')" :error="fieldError('channel_id')">
            <USelect :model-value="draft.channelId ? String(draft.channelId) : ANY" :items="channelItems" class="w-full" :disabled="off" @update:model-value="draft.channelId = $event === ANY ? null : Number($event)" />
          </UFormField>
          <UFormField :label="t('inbox.automation.rules.hoursLabel')" :error="fieldError('hours')">
            <USelect v-model="draft.hours" :items="hoursItems" class="w-full" :disabled="off" />
          </UFormField>
        </div>
        <UFormField :label="t('inbox.automation.rules.matchLabel')" :error="fieldError('match_kind')">
          <USelect v-model="draft.matchKind" :items="matchItems" class="w-full" :disabled="off" data-testid="inbox-rule-match" />
        </UFormField>
        <UFormField v-if="isText" :label="t('inbox.automation.rules.keywords')" :description="t('inbox.automation.rules.keywordsHint')" required :error="matchError ?? fieldError('keywords')">
          <UInputTags v-model="draft.keywords" class="w-full" :disabled="off" :max-length="128" :aria-label="t('inbox.automation.rules.keywords')" data-testid="inbox-rule-keywords" />
        </UFormField>
        <UFormField v-else-if="draft.matchKind === 'option'" :label="t('inbox.automation.rules.optionId')" :description="t('inbox.automation.rules.optionIdHint')" required :error="matchError ?? fieldError('option_id')">
          <UInput v-model="draft.optionId" class="w-full" dir="ltr" maxlength="200" placeholder="btn_1" :disabled="off" data-testid="inbox-rule-option" />
        </UFormField>
        <template v-else-if="draft.matchKind === 'flow'">
          <UFormField :label="t('inbox.automation.rules.flow')" :description="t('inbox.automation.rules.flowHint')" required :error="matchError ?? fieldError('flow_id')">
            <InboxFlowPicker v-if="flowsOn" v-model="draft.flowId" :channel-id="draft.channelId" :known="props.rule?.flow" :disabled="off" :invalid="!!matchError" data-testid="inbox-rule-flow" />
            <!-- Without the forms feature the forms cannot be listed: a stored rule names its own. -->
            <p v-else class="text-sm text-highlighted" data-testid="inbox-rule-flow-name">{{ draft.flowId === null ? '—' : props.rule?.flow?.name }}</p>
          </UFormField>
          <div v-if="draft.flowId !== null && (inputFields.length > 0 || draft.flowFieldKey !== null)" class="liwan-card-grid">
            <UFormField :label="t('inbox.automation.rules.flowField')" :description="t('inbox.automation.rules.flowFieldHint')" :error="fieldError('flow_field_key')">
              <USelect
                :model-value="draft.flowFieldKey ?? ANY_ANSWER"
                :items="flowFieldItems"
                class="w-full"
                :disabled="off"
                data-testid="inbox-rule-flow-field"
                @update:model-value="selectFlowField(String($event))"
              />
            </UFormField>
            <UFormField v-if="draft.flowFieldKey !== null" :label="t('inbox.automation.rules.flowAnswer')" required :error="flowAnswerError ?? fieldError('flow_answer_value')">
              <USelect
                v-if="selectedField && 'options' in selectedField"
                :model-value="draft.flowAnswerValue || undefined"
                :items="flowOptionItems"
                :placeholder="t('inbox.automation.rules.flowAnswerPlaceholder')"
                class="w-full"
                :disabled="off"
                data-testid="inbox-rule-flow-answer"
                @update:model-value="draft.flowAnswerValue = String($event)"
              />
              <USelect
                v-else-if="selectedField?.kind === 'opt_in'"
                :model-value="draft.flowAnswerValue || undefined"
                :items="optInItems"
                :placeholder="t('inbox.automation.rules.flowAnswerPlaceholder')"
                class="w-full"
                :disabled="off"
                data-testid="inbox-rule-flow-answer"
                @update:model-value="draft.flowAnswerValue = String($event)"
              />
              <SharedDateField
                v-else-if="selectedField?.kind === 'date'"
                :model-value="draft.flowAnswerValue || null"
                :disabled="off"
                :aria-label="t('inbox.automation.rules.flowAnswer')"
                data-testid="inbox-rule-flow-answer"
                @update:model-value="draft.flowAnswerValue = $event ?? ''"
              />
              <UInput
                v-else
                v-model="draft.flowAnswerValue"
                class="w-full"
                maxlength="200"
                :disabled="off"
                data-testid="inbox-rule-flow-answer"
              />
            </UFormField>
          </div>
        </template>
      </SharedSubCard>
    </div>

    <div v-show="!isStepped || props.activeStep === 'then'" class="flex flex-col gap-(--liwan-gap-card)" data-testid="inbox-rule-step-then">
      <SharedSubCard class="flex flex-col gap-3">
        <div class="flex items-center gap-2.5">
          <span v-if="!isStepped" class="flex size-6 shrink-0 items-center justify-center rounded-full bg-primary/10 text-xs font-semibold text-primary tabular-nums" aria-hidden="true">2</span>
          <h3 class="text-sm font-semibold text-highlighted">{{ t('inbox.automation.flow.stepThen') }}</h3>
        </div>
        <p v-if="actionError" class="text-sm text-error" role="alert">{{ actionError }}</p>
        <label class="flex items-center gap-3 text-sm font-medium text-highlighted">
          <USwitch v-model="draft.replyEnabled" :disabled="off" data-testid="inbox-rule-reply-enabled" />{{ t('inbox.automation.rules.replyAction') }}
        </label>
        <template v-if="draft.replyEnabled">
          <UAlert v-if="productReplyDropped" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :description="t('inbox.automation.rules.productReplyDropped')" data-testid="inbox-rule-product-reply-dropped" />
          <fieldset class="min-w-0" :disabled="props.readonly">
            <InboxAutoContentEditor v-model="draft.reply" :label="t('inbox.automation.rules.replyAction')" :channel-id="draft.channelId" :kind="channelKind" :twilio="draft.active ? twilio : undefined" />
          </fieldset>
          <UAlert v-if="draft.reply.mode === 'commerce' && !draft.channelId" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :description="t('inbox.catalog.picker.allChannelsWarning')" data-testid="inbox-rule-commerce-warning" />
          <p v-if="replyError ?? fieldError('reply')" class="text-sm text-error" role="alert">{{ replyError ?? fieldError('reply') }}</p>
        </template>
        <div class="liwan-card-grid">
          <UFormField v-if="showDepartment" :label="t('inbox.automation.rules.department')" :error="fieldError('department_id')">
            <USelect :model-value="draft.departmentId ? String(draft.departmentId) : NONE" :items="departmentItems" class="w-full" :disabled="off || !teamWritable" data-testid="inbox-rule-department" @update:model-value="draft.departmentId = $event === NONE ? null : Number($event)" />
          </UFormField>
          <UFormField :label="t('inbox.automation.rules.assignee')" :error="fieldError('assignee_id')">
            <SharedPersonPicker v-model="draft.assigneeId" value-key="user_id" :options="agents.data.value?.items ?? []" :known="props.rule?.assignee ? [props.rule.assignee] : []" :placeholder="t('inbox.automation.rules.noChange')" :disabled="off" :aria-label="t('inbox.automation.rules.assignee')" />
          </UFormField>
        </div>
        <div class="liwan-card-grid">
          <UFormField :label="t('inbox.automation.rules.tags')" :error="fieldError('tag_ids')">
            <USelectMenu v-model="draft.tagIds" multiple value-key="id" label-key="name" :items="tagItems" class="w-full" :disabled="off" :placeholder="t('inbox.automation.rules.noChange')" :aria-label="t('inbox.automation.rules.tags')" />
          </UFormField>
          <UFormField :label="t('inbox.automation.rules.priority')" :error="fieldError('priority')">
            <USelect :model-value="draft.priority ?? NONE" :items="priorityItems" class="w-full" :disabled="off" @update:model-value="draft.priority = $event === NONE ? null : ($event as typeof draft.priority)" />
          </UFormField>
        </div>
        <label class="flex items-center gap-3 text-sm font-medium text-highlighted">
          <USwitch v-model="draft.resolve" :disabled="off" />{{ t('inbox.automation.rules.resolveAction') }}
        </label>
        <p v-if="fieldError('resolve')" class="text-sm text-error" role="alert">{{ fieldError('resolve') }}</p>
      </SharedSubCard>
    </div>

    <div v-show="!isStepped || props.activeStep === 'after'" class="flex flex-col gap-(--liwan-gap-card)" data-testid="inbox-rule-step-after">
      <SharedSubCard class="flex flex-col gap-3">
        <div class="flex items-center gap-2.5">
          <span v-if="!isStepped" class="flex size-6 shrink-0 items-center justify-center rounded-full bg-primary/10 text-xs font-semibold text-primary tabular-nums" aria-hidden="true">3</span>
          <h3 class="text-sm font-semibold text-highlighted">{{ t('inbox.automation.flow.stepAfter') }}</h3>
        </div>
        <label class="flex items-start gap-3 text-sm">
          <USwitch v-model="draft.stop" class="mt-0.5" :disabled="off" data-testid="inbox-rule-stop" />
          <span><span class="block font-medium text-highlighted">{{ t('inbox.automation.rules.stop') }}</span><span class="block text-xs text-muted">{{ t('inbox.automation.rules.stopHint') }}</span></span>
        </label>
      </SharedSubCard>
    </div>

    <SharedFormActions v-if="!props.readonly && isStepped">
      <div class="flex flex-wrap items-center gap-2">
        <UButton
          v-if="props.activeStep === 'when'"
          color="neutral"
          variant="outline"
          :to="props.backTo"
          :disabled="off"
          :label="t('app.cancel')"
          data-testid="inbox-rule-cancel"
        />
        <template v-else>
          <UButton
            type="button"
            color="neutral"
            variant="outline"
            icon="i-lucide-arrow-left"
            :ui="{ leadingIcon: 'rtl:rotate-180' }"
            :disabled="off"
            :label="t('states.previous')"
            data-testid="inbox-rule-prev"
            @click="emit('prev')"
          />
          <UButton
            color="neutral"
            variant="ghost"
            :to="props.backTo"
            :disabled="off"
            :label="t('app.cancel')"
            data-testid="inbox-rule-cancel"
          />
        </template>
      </div>
      <div class="ms-auto flex flex-wrap items-center gap-2">
        <UButton
          v-if="props.activeStep !== 'after'"
          type="submit"
          color="primary"
          trailing-icon="i-lucide-arrow-right"
          :ui="{ trailingIcon: 'rtl:rotate-180' }"
          :disabled="off"
          :label="t('states.next')"
          data-testid="inbox-rule-next"
        />
        <UButton
          v-else
          type="submit"
          color="primary"
          icon="i-lucide-check"
          :disabled="off"
          :loading="isPending"
          :label="props.rule ? t('app.save') : t('inbox.automation.rules.create')"
          data-testid="inbox-rule-submit"
        />
      </div>
    </SharedFormActions>
    <div v-else-if="!props.readonly" class="flex justify-end gap-2">
      <UButton :to="props.backTo" color="neutral" variant="outline" :disabled="off" :label="t('app.cancel')" />
      <UButton type="submit" :disabled="off" :loading="isPending" :label="props.rule ? t('app.save') : t('inbox.automation.rules.create')" data-testid="inbox-rule-submit" />
    </div>
  </form>
</template>
