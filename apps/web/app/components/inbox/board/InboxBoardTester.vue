<script setup lang="ts">
import type { InboxRuleTestFlowAnswers, InboxRuleTestResult } from '@liwan/contracts'
import InboxFlowPicker from '@/components/inbox/InboxFlowPicker.vue'
import { flowInputFields, ruleMatchKinds } from '@/composables/inbox/inboxAutomation'
import type { InboxBoardChannel } from '@/composables/inbox/inboxBoardNodes'
import { localInputToUtc } from '@/composables/inbox/inboxCampaignParams'
import { useInboxFlowsOpen } from '@/composables/inbox/inboxFeatures'
import { useTestInboxRules } from '@/composables/inbox/useInboxAutomation'
import { useInboxFlow } from '@/composables/inbox/useInboxFlows'

// "Try it": a sample customer message, form submission or option choice on the board's channel, answered with what the
// automation would do: inside or outside hours, the welcome or away message, and the rules that match in order.
// A dry run on the server; nothing is sent and no conversation changes. The board lights the steps of the result.
const result = defineModel<InboxRuleTestResult | null>('result', { default: null })
const props = defineProps<{ channel: InboxBoardChannel | null }>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const { mutate: run, isPending } = useTestInboxRules()
const channelId = computed(() => props.channel?.id ?? null)
type TestMode = 'text' | 'flow' | 'option'
const mode = ref<TestMode>('text')
const EMPTY = '__empty__'
const text = ref('')
const optionId = ref('')
const flowId = ref<number | null>(null)
/** The moment to try, in the browser's time; empty is now. */
const at = ref('')
const flowAnswers = ref<InboxRuleTestFlowAnswers>({})
const selectedFlow = useInboxFlow(() => (mode.value === 'flow' ? flowId.value : null))
const inputFields = computed(() => flowInputFields(selectedFlow.data.value))
// A form can be tried where a rule may wait for one: with the forms module on, and not on TikTok.
const flowsOpen = useInboxFlowsOpen()
const modes = computed(() => (['text', 'flow', 'option'] as const)
  .filter(value => value !== 'flow' || (flowsOpen.value && ruleMatchKinds(props.channel?.kind ?? 'whatsapp').includes('flow'))))
const modeItems = computed(() => modes.value.map(value => ({ value, label: t(`inbox.automation.test.modes.${value}`) })))
watch(modes, (offered) => { if (!offered.includes(mode.value)) mode.value = 'text' }, { flush: 'sync' })
const optInItems = computed(() => [
  { value: EMPTY, label: t('inbox.automation.test.noAnswer') },
  { value: 'true', label: t('inbox.automation.rules.flowOptInYes') },
  { value: 'false', label: t('inbox.automation.rules.flowOptInNo') },
])
const off = computed(() => !hydrated.value || channelId.value === null)
const canRun = computed(() => !off.value && !isPending.value)

watch(flowId, () => { flowAnswers.value = {} }, { flush: 'sync' })
// A form belongs to one channel, and so does a result.
watch(channelId, () => {
  flowId.value = null
  result.value = null
}, { flush: 'sync' })

const choiceItems = (options: readonly { key: string; title: string }[]) => [
  { value: EMPTY, label: t('inbox.automation.test.noAnswer') },
  ...options.map(option => ({ value: option.key, label: option.title })),
]
const checkboxItems = (options: readonly { key: string; title: string }[]) => options.map(option => ({ value: option.key, label: option.title }))
const stringAnswer = (key: string) => (typeof flowAnswers.value[key] === 'string' ? flowAnswers.value[key] : '')
const arrayAnswer = (key: string) => (Array.isArray(flowAnswers.value[key]) ? flowAnswers.value[key] : [])
const optInAnswer = (key: string) => (typeof flowAnswers.value[key] === 'boolean' ? String(flowAnswers.value[key]) : EMPTY)

function setSingleChoice(key: string, value: string) {
  if (value === EMPTY || !value) delete flowAnswers.value[key]
  else flowAnswers.value[key] = value
}

function setCheckboxAnswer(key: string, values: string[]) {
  if (!values.length) delete flowAnswers.value[key]
  else flowAnswers.value[key] = [...values]
}

function setOptInAnswer(key: string, value: string) {
  if (value === 'true') flowAnswers.value[key] = true
  else if (value === 'false') flowAnswers.value[key] = false
  else delete flowAnswers.value[key]
}

function setDateAnswer(key: string, value: string | null) {
  if (!value) delete flowAnswers.value[key]
  else flowAnswers.value[key] = value
}

function setTextAnswer(key: string, value: string) {
  if (!value) delete flowAnswers.value[key]
  else flowAnswers.value[key] = value
}

function cleanedFlowAnswers(): InboxRuleTestFlowAnswers | undefined {
  if (mode.value !== 'flow' || flowId.value === null) return undefined
  const cleaned: InboxRuleTestFlowAnswers = {}
  for (const [key, value] of Object.entries(flowAnswers.value)) {
    if (typeof value === 'boolean') cleaned[key] = value
    else if (Array.isArray(value)) {
      const items = value.map(item => item.trim()).filter(Boolean)
      if (items.length) cleaned[key] = items
    } else {
      const trimmed = value.trim()
      if (trimmed) cleaned[key] = trimmed
    }
  }
  return Object.keys(cleaned).length ? cleaned : undefined
}

function submit() {
  const triedOn = channelId.value
  if (!canRun.value || triedOn === null) return
  const answers = cleanedFlowAnswers()
  run({
    channel_id: triedOn,
    text: mode.value === 'text' ? text.value.trim() || null : null,
    option_id: mode.value === 'option' ? optionId.value.trim() || null : null,
    flow_id: mode.value === 'flow' ? flowId.value : null,
    ...(answers ? { flow_answers: answers } : {}),
    at: localInputToUtc(at.value),
  }, {
    // The answer of a channel the board has left says nothing about this one.
    onSuccess: (value) => { if (channelId.value === triedOn) result.value = value },
    onError: e => toast.add({ title: e instanceof Error ? e.message : t('errors.generic'), color: 'error' }),
  })
}
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('inbox.automation.test.title')" :description="t('inbox.automation.test.hint')">
    <form class="liwan-form" novalidate data-testid="inbox-rule-test" @submit.prevent="submit">
      <div class="liwan-card-grid">
        <UFormField :label="t('inbox.automation.test.mode')">
          <SharedSegmentedControl
            :model-value="mode"
            :items="modeItems"
            :label="t('inbox.automation.test.mode')"
            :disabled="off"
            data-testid="inbox-rule-test-mode"
            @update:model-value="mode = $event as TestMode"
          />
        </UFormField>
        <UFormField :label="t('inbox.automation.test.hours')" :description="t('inboxBoard.tester.atHint')">
          <UInput v-model="at" type="datetime-local" class="w-full" dir="ltr" :disabled="off" data-testid="inbox-rule-test-at" />
        </UFormField>
      </div>
      <UFormField v-if="mode === 'text'" :label="t('inbox.automation.test.message')">
        <UTextarea v-model="text" class="w-full" :rows="2" autoresize :maxlength="4096" :placeholder="t('inbox.automation.test.messagePlaceholder')" :disabled="off" data-testid="inbox-rule-test-text" />
      </UFormField>
      <template v-else-if="mode === 'flow'">
        <UFormField :label="t('inbox.automation.test.flow')" :description="t('inbox.automation.test.flowHint')">
          <InboxFlowPicker v-model="flowId" :channel-id="channelId" :disabled="off" data-testid="inbox-rule-test-flow" />
        </UFormField>
        <SharedSubCard v-if="flowId !== null && inputFields.length > 0" class="flex flex-col gap-3" data-testid="inbox-rule-test-flow-answers">
          <div>
            <p class="text-sm font-medium text-highlighted">{{ t('inbox.automation.test.flowAnswers') }}</p>
            <p class="text-xs text-muted">{{ t('inbox.automation.test.flowAnswersHint') }}</p>
          </div>
          <div class="liwan-card-grid">
            <UFormField v-for="field in inputFields" :key="field.key" :label="field.label">
              <USelect
                v-if="field.kind === 'dropdown' || field.kind === 'radio'"
                :model-value="stringAnswer(field.key) || EMPTY"
                :items="choiceItems(field.options)"
                class="w-full"
                :disabled="off"
                :data-testid="`inbox-rule-test-answer-${field.key}`"
                @update:model-value="setSingleChoice(field.key, String($event))"
              />
              <USelectMenu
                v-else-if="field.kind === 'checkbox'"
                multiple
                value-key="value"
                label-key="label"
                :model-value="arrayAnswer(field.key)"
                :items="checkboxItems(field.options)"
                class="w-full"
                :placeholder="t('inbox.automation.test.noAnswer')"
                :aria-label="field.label"
                :disabled="off"
                :data-testid="`inbox-rule-test-answer-${field.key}`"
                @update:model-value="setCheckboxAnswer(field.key, $event as string[])"
              />
              <USelect
                v-else-if="field.kind === 'opt_in'"
                :model-value="optInAnswer(field.key)"
                :items="optInItems"
                class="w-full"
                :disabled="off"
                :data-testid="`inbox-rule-test-answer-${field.key}`"
                @update:model-value="setOptInAnswer(field.key, String($event))"
              />
              <SharedDateField
                v-else-if="field.kind === 'date'"
                :model-value="stringAnswer(field.key) || null"
                :disabled="off"
                :aria-label="field.label"
                :data-testid="`inbox-rule-test-answer-${field.key}`"
                @update:model-value="setDateAnswer(field.key, $event)"
              />
              <UInput
                v-else
                :model-value="stringAnswer(field.key)"
                class="w-full"
                maxlength="200"
                :disabled="off"
                :data-testid="`inbox-rule-test-answer-${field.key}`"
                @update:model-value="setTextAnswer(field.key, String($event))"
              />
            </UFormField>
          </div>
        </SharedSubCard>
      </template>
      <UFormField v-else :label="t('inbox.automation.test.option')" :description="t('inbox.automation.test.optionHint')">
        <UInput v-model="optionId" class="w-full" dir="ltr" placeholder="btn_1" :disabled="off" data-testid="inbox-rule-test-option" />
      </UFormField>
      <div class="flex justify-end gap-2">
        <UButton v-if="result" type="button" color="neutral" variant="outline" :disabled="off" :label="t('inboxBoard.tester.clear')" data-testid="inbox-rule-test-clear" @click="result = null" />
        <UButton type="submit" icon="i-lucide-flask-conical" :disabled="!canRun" :loading="isPending" :label="t('inbox.automation.test.run')" data-testid="inbox-rule-test-run" />
      </div>
    </form>

    <div v-if="result" class="mt-4 flex flex-col gap-3 rounded-control border border-default bg-elevated/50 p-3.5 text-sm" role="status" data-testid="inbox-rule-test-result">
      <div class="flex flex-wrap items-center gap-2">
        <span
          class="inline-flex items-center gap-1.5 rounded-inner border px-2.5 py-1 text-xs font-medium"
          :class="result.inside_hours ? 'border-primary/40 bg-primary/10 text-highlighted' : 'border-status-warning bg-status-warning-soft text-status-warning-foreground'"
        >
          <UIcon :name="result.inside_hours ? 'i-lucide-sun' : 'i-lucide-moon'" class="size-3.5 shrink-0" aria-hidden="true" />
          <span>{{ t('inbox.automation.test.hours') }}: {{ result.inside_hours ? t('inbox.automation.test.inside') : t('inbox.automation.test.outside') }}</span>
        </span>
        <span class="inline-flex items-center gap-1.5 rounded-inner border border-default bg-default px-2.5 py-1 text-xs" data-testid="inbox-rule-test-auto">
          <UIcon name="i-lucide-bot-message-square" class="size-3.5 shrink-0 text-muted" aria-hidden="true" />
          <span class="font-medium text-highlighted">{{ t('inbox.automation.test.autoMessage') }}:</span>
          <span class="text-muted">{{ result.auto_message ? t(`inbox.automation.test.auto.${result.auto_message}`) : t('inbox.automation.test.none') }}</span>
        </span>
      </div>
      <div class="flex flex-col gap-1.5" data-testid="inbox-rule-test-rules">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <p class="text-xs font-semibold text-highlighted">{{ t('inbox.automation.test.rules') }}</p>
          <p v-if="result.rules.length" class="text-xs text-primary">{{ t('inbox.automation.test.highlightedHint') }}</p>
        </div>
        <p v-if="!result.rules.length" class="text-xs text-muted">{{ t('inbox.automation.test.noRules') }}</p>
        <ol v-else class="flex flex-wrap items-center gap-2">
          <li
            v-for="(rule, index) in result.rules"
            :key="rule.id"
            class="inline-flex items-center gap-1.5 rounded-inner border border-primary/40 bg-default px-2.5 py-1 text-xs font-medium text-highlighted"
          >
            <span class="flex size-5 shrink-0 items-center justify-center rounded-full bg-primary text-xs font-semibold text-primary-foreground tabular-nums">{{ index + 1 }}</span>
            <span>{{ rule.name }}</span>
          </li>
        </ol>
      </div>
    </div>
  </SharedRecordSection>
</template>
