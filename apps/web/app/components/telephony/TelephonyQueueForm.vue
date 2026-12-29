<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  TelephonyQueueSchema,
  TelephonyPromptListSchema,
  type TelephonyHoldMusic,
  type TelephonyQueue,
  type TelephonyQueueList,
  type TelephonyQueueRecording,
  type TelephonyQueueStrategy,
  type TelephonyQueueWrite,
} from '@liwan/contracts'
import {
  destinationDraft,
  destinationIncomplete,
  destinationWrite,
  extensionItems,
  extensionLabel,
  type DestinationDraft,
} from '@/composables/telephony/destinationDraft'
import {
  defaultOf,
  rangeOf,
  TELEPHONY_QUEUES_KEY,
  upsertQueueInList,
  useTelephonyExtensionsQuery,
  useTelephonyOptionsQuery,
  useTelephonyQueuesQuery,
  useTelephonySettingsQuery,
} from '@/composables/telephony/queuePresentation'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'
import { ApiError } from '@/composables/useApi'
import TelephonyDestinationField from './TelephonyDestinationField.vue'

/*
 * Create or edit one call queue. Used inside `SharedActionModal` on `/settings/apps/telephony/queues/new` and on the
 * full edit page `/settings/apps/telephony/queues/<id>/edit`. A new queue starts from the tenant's queue defaults
 * (`GET /settings`) and the declared defaults of `GET /settings/options`; members ring in the order listed.
 */
const FORM_FIELDS = new Set([
  'name', 'number', 'active', 'strategy', 'members', 'maxWaitSeconds', 'maxWaitingCallers', 'noAnswerRetries',
  'callbackEnabled', 'callbackDelaySeconds', 'callbackPromptId',
  'holdMusic', 'waitTimeAnnouncement', 'positionAnnouncement', 'positionAnnouncementSeconds', 'recording', 'noAnswerDestination',
])
const BASICS_FIELDS = new Set(['name', 'number', 'active'])
const MEMBERS_FIELDS = new Set(['strategy', 'members'])
const WAITING_FIELDS = new Set([
  'maxWaitSeconds', 'maxWaitingCallers', 'noAnswerRetries', 'holdMusic',
  'waitTimeAnnouncement', 'positionAnnouncement', 'positionAnnouncementSeconds',
  'callbackEnabled', 'callbackDelaySeconds', 'callbackPromptId',
])
const FALLBACK_FIELDS = new Set(['noAnswerDestination', 'recording'])

type TelephonyQueueStep = 'basics' | 'members' | 'waiting' | 'fallback'

const props = defineProps<{
  callbackAvailable?: boolean
  queue?: TelephonyQueue
  backTo: string
  activeStep?: TelephonyQueueStep
}>()
const emit = defineEmits<{
  saved: [queue: TelephonyQueue]
  next: []
  prev: []
  'error-step': [step: TelephonyQueueStep]
}>()

const isStepped = computed(() => props.activeStep !== undefined)

const { t } = useI18n()
const { $api } = useApi()
const hydrated = useHydrated()
const { locked: supportLocked, reason: supportReason } = useApprovalSettingsLock()
const queryClient = useQueryClient()

const settingsQuery = useTelephonySettingsQuery()
const optionsQuery = useTelephonyOptionsQuery()
const extensionsQuery = useTelephonyExtensionsQuery()
const queuesQuery = useTelephonyQueuesQuery()
const promptsQuery = useQuery({
  queryKey: ['telephony', 'prompts'],
  enabled: computed(() => Boolean(props.callbackAvailable)),
  queryFn: ({ signal }) => $api('/api/v1/telephony/prompts', { schema: TelephonyPromptListSchema, signal }),
})
const promptItems = computed(() => (promptsQuery.data.value?.items ?? []).map(prompt => ({ value: String(prompt.id), label: prompt.name })))
const sources = computed(() => [settingsQuery, optionsQuery, extensionsQuery, queuesQuery, ...(props.callbackAvailable ? [promptsQuery] : [])])
const ready = computed(() => sources.value.every(source => source.data.value !== undefined))
const loadError = computed(() => (ready.value ? null : sources.value.find(source => source.error.value)?.error.value ?? null))
const options = computed(() => optionsQuery.data.value)

function retry() {
  for (const source of sources.value) void source.refetch()
}

const form = reactive({
  name: props.queue?.name ?? '',
  number: props.queue?.number ?? '',
  active: props.queue?.active ?? true,
  strategy: (props.queue?.strategy ?? 'longest_idle') as TelephonyQueueStrategy,
  memberIds: [...(props.queue?.members ?? [])].sort((a, b) => a.position - b.position).map(member => member.extension.id),
  maxWaitSeconds: props.queue?.maxWaitSeconds ?? 300,
  maxWaitingCallers: props.queue?.maxWaitingCallers ?? 0,
  noAnswerRetries: props.queue?.noAnswerRetries ?? 3,
  holdMusic: (props.queue?.holdMusic ?? 'default') as TelephonyHoldMusic,
  positionAnnouncement: props.queue?.positionAnnouncement ?? false,
  waitTimeAnnouncement: props.queue?.waitTimeAnnouncement ?? false,
  positionAnnouncementSeconds: props.queue?.positionAnnouncementSeconds ?? 45,
  callbackEnabled: props.queue?.callbackEnabled ?? false,
  callbackDelaySeconds: props.queue?.callbackDelaySeconds ?? 30,
  callbackPromptId: props.queue?.callbackPromptId ? String(props.queue.callbackPromptId) : '',
  recording: (props.queue?.recording ?? 'policy') as TelephonyQueueRecording,
  noAnswer: destinationDraft(props.queue?.noAnswerDestination ?? null, 'hangup') as DestinationDraft,
})

const submitting = ref(false)
const saved = ref(false)
const summaryError = ref<string | null>(null)
const fieldErrors = ref<Record<string, string>>({})
const initialSnapshot = ref(JSON.stringify(form))
const dirty = computed(() => !saved.value && JSON.stringify(form) !== initialSnapshot.value)
const locked = computed(() => !hydrated.value || submitting.value || !ready.value)

// The defaults arrive with the reads; nothing is editable before them, so applying them overwrites no input.
let defaultsApplied = Boolean(props.queue)
watch(ready, (isReady) => {
  const settings = settingsQuery.data.value
  if (!isReady || defaultsApplied || !settings) return
  defaultsApplied = true
  Object.assign(form, {
    strategy: settings.queueDefaultStrategy,
    holdMusic: settings.queueDefaultHoldMusic,
    maxWaitingCallers: settings.queueDefaultMaxWaitingCallers,
    maxWaitSeconds: defaultOf(options.value, 'maxWaitSeconds', form.maxWaitSeconds),
    noAnswerRetries: defaultOf(options.value, 'noAnswerRetries', form.noAnswerRetries),
    callbackEnabled: defaultOf(options.value, 'callbackEnabled', form.callbackEnabled),
    callbackDelaySeconds: defaultOf(options.value, 'callbackDelaySeconds', form.callbackDelaySeconds),
    positionAnnouncement: defaultOf(options.value, 'positionAnnouncement', form.positionAnnouncement),
    waitTimeAnnouncement: defaultOf(options.value, 'waitTimeAnnouncement', form.waitTimeAnnouncement),
    positionAnnouncementSeconds: defaultOf(options.value, 'positionAnnouncementSeconds', form.positionAnnouncementSeconds),
    recording: defaultOf<string>(options.value, 'recording', form.recording) as TelephonyQueueRecording,
  })
  initialSnapshot.value = JSON.stringify(form)
}, { immediate: true })

watch(form, () => {
  if (Object.keys(fieldErrors.value).length) fieldErrors.value = {}
}, { deep: true })

const strategyOptions = computed(() => (options.value?.enums.strategy ?? []).map(value => ({
  value,
  label: t(`telephony.queue.strategy.${value}`),
  description: t(`telephony.queue.strategyHint.${value}`),
})))
const recordingOptions = computed(() => (options.value?.enums.recording ?? []).map(value => ({
  value,
  label: t(`telephony.queue.recording.${value}`),
  description: t(`telephony.queue.recordingHint.${value}`),
})))
const holdMusicItems = computed(() => (options.value?.enums.holdMusic ?? []).map(value => ({ value, label: t(`telephony.queue.holdMusic.${value}`) })))

const extensions = computed(() => extensionsQuery.data.value?.items ?? [])
const memberLabel = (id: number) => {
  const current = extensions.value.find(extension => extension.id === id)
  if (current) return extensionLabel(current.number, current.user?.name)
  const member = props.queue?.members.find(entry => entry.extension.id === id)
  return member ? extensionLabel(member.extension.number, member.extension.userName) : String(id)
}
const addableMembers = computed(() => extensions.value
  .filter(extension => extension.active && !form.memberIds.includes(extension.id))
  .map(extension => ({ value: String(extension.id), label: extensionLabel(extension.number, extension.user?.name) })))

function addMember(value: unknown) {
  const id = Number(value)
  if (locked.value || !id || form.memberIds.includes(id)) return
  form.memberIds.push(id)
}

function removeMember(index: number) {
  if (!locked.value) form.memberIds.splice(index, 1)
}

function moveMember(index: number, step: -1 | 1) {
  const target = index + step
  if (locked.value || target < 0 || target >= form.memberIds.length) return
  const [id] = form.memberIds.splice(index, 1)
  form.memberIds.splice(target, 0, id!)
}

const destinationExtensions = computed(() => {
  const stored = props.queue?.noAnswerDestination.extension
  return extensionItems(extensions.value, stored ? [stored] : [])
})
// A queue never sends its unanswered callers back to itself.
const destinationQueues = computed(() => (queuesQuery.data.value?.items ?? [])
  .filter(queue => queue.id !== props.queue?.id && (queue.active || String(queue.id) === form.noAnswer.queueId))
  .map(queue => ({ value: String(queue.id), label: `${queue.number} · ${queue.name}` })))

function stepForServerField(field: string | undefined): TelephonyQueueStep | null {
  if (!field) return null
  if (BASICS_FIELDS.has(field)) return 'basics'
  if (MEMBERS_FIELDS.has(field)) return 'members'
  if (WAITING_FIELDS.has(field)) return 'waiting'
  if (FALLBACK_FIELDS.has(field)) return 'fallback'
  return null
}

function validateBasics(): Record<string, string> {
  if (!form.name.trim()) return { name: t('telephony.queue.nameRequired') }
  if (!/^\d{2,10}$/.test(form.number.trim())) return { number: t('telephony.queue.numberInvalid') }
  return {}
}

function validateWaiting(): Record<string, string> {
  if (form.callbackEnabled && !form.callbackPromptId) return { callbackPromptId: t('telephony.queue.callbackPromptRequired') }
  if (form.callbackEnabled && (form.callbackDelaySeconds < 15 || form.callbackDelaySeconds > 300 || form.callbackDelaySeconds >= form.maxWaitSeconds)) return { callbackDelaySeconds: t('telephony.queue.callbackDelayInvalid') }
  return {}
}

function validateFallback(): Record<string, string> {
  if (destinationIncomplete(form.noAnswer)) return { noAnswerDestination: t('telephony.destination.incomplete') }
  return {}
}

function validate(): Record<string, string> {
  const basics = validateBasics()
  if (Object.keys(basics).length) return basics
  const waiting = validateWaiting()
  if (Object.keys(waiting).length) return waiting
  return validateFallback()
}

function validateStep(target: TelephonyQueueStep): boolean {
  if (!ready.value) return false
  if (target === 'basics') {
    const errors = validateBasics()
    fieldErrors.value = errors
    return Object.keys(errors).length === 0
  }
  if (target === 'members') return true
  if (target === 'waiting') {
    const errors = validateWaiting()
    fieldErrors.value = errors
    return Object.keys(errors).length === 0
  }
  const fallbackErrors = validateFallback()
  if (Object.keys(fallbackErrors).length) {
    fieldErrors.value = fallbackErrors
    return false
  }
  if (!validateStep('basics')) {
    emit('error-step', 'basics')
    return false
  }
  if (!validateStep('waiting')) {
    emit('error-step', 'waiting')
    return false
  }
  return true
}

function buildPayload(): TelephonyQueueWrite {
  return {
    name: form.name.trim(),
    number: form.number.trim(),
    active: form.active,
    strategy: form.strategy,
    members: form.memberIds.map((extensionId, index) => ({ extensionId, position: index + 1 })),
    maxWaitSeconds: form.maxWaitSeconds,
    maxWaitingCallers: form.maxWaitingCallers,
    noAnswerRetries: form.noAnswerRetries,
    holdMusic: form.holdMusic,
    positionAnnouncement: form.positionAnnouncement,
    waitTimeAnnouncement: form.waitTimeAnnouncement,
    positionAnnouncementSeconds: form.positionAnnouncementSeconds,
    // A locked save leaves the choice out: a queue carries no revision, so an old page would send its old value back.
    ...(supportLocked.value ? {} : { recording: form.recording }),
    callbackEnabled: form.callbackEnabled,
    callbackDelaySeconds: form.callbackDelaySeconds,
    callbackPromptId: form.callbackPromptId ? Number(form.callbackPromptId) : null,
    noAnswerDestination: destinationWrite({ ...form.noAnswer, type: form.noAnswer.type === 'none' ? 'hangup' : form.noAnswer.type }),
  }
}

async function submit() {
  if (locked.value) return
  summaryError.value = null
  if (isStepped.value) {
    if (!validateStep('fallback')) return
  } else {
    fieldErrors.value = validate()
    if (Object.keys(fieldErrors.value).length) return
  }

  submitting.value = true
  try {
    const written = await $api(props.queue ? `/api/v1/telephony/queues/${props.queue.id}` : '/api/v1/telephony/queues', {
      method: props.queue ? 'PATCH' : 'POST',
      body: buildPayload(),
      schema: TelephonyQueueSchema,
    })
    const cached = queryClient.getQueryData<TelephonyQueueList>(TELEPHONY_QUEUES_KEY)
    queryClient.setQueryData(TELEPHONY_QUEUES_KEY, upsertQueueInList(cached, written))
    initialSnapshot.value = JSON.stringify(form)
    if (!props.queue) saved.value = true
    emit('saved', written)
  } catch (error) {
    if (error instanceof ApiError) {
      summaryError.value = error.message
      if (error.field && FORM_FIELDS.has(error.field)) fieldErrors.value = { [error.field]: error.message }
      if (isStepped.value) {
        const targetStep = stepForServerField(error.field)
        if (targetStep) emit('error-step', targetStep)
      }
    } else {
      summaryError.value = t('errors.generic')
    }
  } finally {
    submitting.value = false
  }
}

function onFormSubmit() {
  if (locked.value) return
  if (isStepped.value && props.activeStep !== 'fallback') {
    emit('next')
    return
  }
  return submit()
}

defineExpose({ validateStep, submit, isPending: submitting })
</script>

<template>
  <SharedPageState :loading="!ready && !loadError" :error="loadError" @retry="retry">
    <form class="grid gap-(--liwan-gap-card)" novalidate data-testid="telephony-queue-form" @submit.prevent="onFormSubmit">
      <SharedUnsavedChanges :dirty="dirty" />

      <UAlert
        v-if="summaryError"
        role="alert"
        color="error"
        variant="subtle"
        icon="i-lucide-circle-alert"
        :description="summaryError"
        data-testid="telephony-queue-form-error"
      />

      <div v-show="!isStepped || props.activeStep === 'basics'" class="grid gap-(--liwan-gap-card)" data-testid="telephony-queue-step-basics">
        <SharedFormSection panel :title="t('telephony.queue.basicsTitle')">
        <div class="grid gap-(--liwan-gap-card)">
          <div class="liwan-auto-grid liwan-field-grid">
            <UFormField name="queue-name" :label="t('telephony.queue.name')" required :error="fieldErrors.name">
              <UInput v-model="form.name" class="w-full" maxlength="80" :placeholder="t('telephony.queue.namePlaceholder')" :disabled="locked" data-testid="telephony-queue-name" />
            </UFormField>
            <UFormField name="queue-number" :label="t('telephony.queue.number')" :help="t('telephony.queue.numberHint')" required :error="fieldErrors.number">
              <UInput v-model="form.number" class="w-full" dir="ltr" inputmode="numeric" maxlength="10" placeholder="6000" :disabled="locked" data-testid="telephony-queue-number" />
            </UFormField>
          </div>
          <SharedSettingRow :label="t('telephony.queue.active')" :description="t('telephony.queue.activeHint')">
            <USwitch v-model="form.active" :aria-label="t('telephony.queue.active')" :disabled="locked" data-testid="telephony-queue-active" />
          </SharedSettingRow>
        </div>
        </SharedFormSection>
      </div>

      <div v-show="!isStepped || props.activeStep === 'members'" class="grid gap-(--liwan-gap-card)" data-testid="telephony-queue-step-members">
        <SharedFormSection panel :title="t('telephony.queue.membersTitle')" :description="t('telephony.queue.membersHint')">
        <div class="grid gap-(--liwan-gap-card)">
          <UFormField name="queue-strategy" :label="t('telephony.queue.strategyLabel')" :error="fieldErrors.strategy">
            <SharedOptionCards
              :model-value="form.strategy"
              :options="strategyOptions"
              :label="t('telephony.queue.strategyLabel')"
              :disabled="locked"
              data-testid="telephony-queue-strategy"
              @update:model-value="form.strategy = $event as TelephonyQueueStrategy"
            />
          </UFormField>

          <UAlert v-if="fieldErrors.members" role="alert" color="error" variant="subtle" :description="fieldErrors.members" />

          <ol v-if="form.memberIds.length" class="grid gap-2" data-testid="telephony-queue-members">
            <li v-for="(memberId, index) in form.memberIds" :key="memberId" class="flex items-center gap-2 text-sm" :data-testid="`telephony-queue-member-${memberId}`">
              <span class="w-6 shrink-0 tabular-nums text-muted">{{ index + 1 }}</span>
              <span class="min-w-0 flex-1 truncate"><bdi>{{ memberLabel(memberId) }}</bdi></span>
              <UButton type="button" color="neutral" variant="ghost" size="sm" square icon="i-lucide-chevron-up" :aria-label="t('telephony.queue.memberUp', { name: memberLabel(memberId) })" :disabled="locked || index === 0" :data-testid="`telephony-queue-member-up-${memberId}`" @click="moveMember(index, -1)" />
              <UButton type="button" color="neutral" variant="ghost" size="sm" square icon="i-lucide-chevron-down" :aria-label="t('telephony.queue.memberDown', { name: memberLabel(memberId) })" :disabled="locked || index === form.memberIds.length - 1" :data-testid="`telephony-queue-member-down-${memberId}`" @click="moveMember(index, 1)" />
              <UButton type="button" color="neutral" variant="ghost" size="sm" square icon="i-lucide-trash-2" :aria-label="t('telephony.queue.memberRemove', { name: memberLabel(memberId) })" :disabled="locked" :data-testid="`telephony-queue-member-remove-${memberId}`" @click="removeMember(index)" />
            </li>
          </ol>
          <p v-else class="text-sm text-muted">{{ t('telephony.queue.membersEmpty') }}</p>

          <UFormField v-if="addableMembers.length" name="queue-member-add" :label="t('telephony.queue.memberAdd')">
            <USelect
              :model-value="undefined"
              :items="addableMembers"
              :placeholder="t('telephony.destination.chooseExtension')"
              class="w-full"
              :disabled="locked"
              data-testid="telephony-queue-member-add"
              @update:model-value="addMember"
            />
          </UFormField>
        </div>
        </SharedFormSection>
      </div>

      <div v-show="!isStepped || props.activeStep === 'waiting'" class="grid gap-(--liwan-gap-card)" data-testid="telephony-queue-step-waiting">
        <SharedFormSection panel :title="t('telephony.queue.waitingTitle')">
        <div class="grid gap-(--liwan-gap-card)">
          <div class="liwan-auto-grid liwan-field-grid">
            <UFormField name="queue-max-wait" :label="t('telephony.queue.maxWaitSeconds')" :help="t('telephony.queue.maxWaitSecondsHint')" :error="fieldErrors.maxWaitSeconds">
              <UInputNumber v-model="form.maxWaitSeconds" class="w-full" v-bind="rangeOf(options, 'maxWaitSeconds')" :disabled="locked" data-testid="telephony-queue-max-wait" />
            </UFormField>
            <UFormField name="queue-max-callers" :label="t('telephony.queue.maxWaitingCallers')" :help="t('telephony.queue.maxWaitingCallersHint')" :error="fieldErrors.maxWaitingCallers">
              <UInputNumber v-model="form.maxWaitingCallers" class="w-full" v-bind="rangeOf(options, 'maxWaitingCallers')" :disabled="locked" data-testid="telephony-queue-max-callers" />
            </UFormField>
            <UFormField name="queue-retries" :label="t('telephony.queue.noAnswerRetries')" :help="t('telephony.queue.noAnswerRetriesHint')" :error="fieldErrors.noAnswerRetries">
              <UInputNumber v-model="form.noAnswerRetries" class="w-full" v-bind="rangeOf(options, 'noAnswerRetries')" :disabled="locked" data-testid="telephony-queue-retries" />
            </UFormField>
            <UFormField name="queue-hold-music" :label="t('telephony.queue.holdMusicLabel')" :error="fieldErrors.holdMusic">
              <USelect v-model="form.holdMusic" :items="holdMusicItems" class="w-full" :disabled="locked" data-testid="telephony-queue-hold-music" />
            </UFormField>
          </div>
          <SharedSettingRow :label="t('telephony.queue.positionAnnouncement')" :description="t('telephony.queue.positionAnnouncementHint')">
            <USwitch v-model="form.positionAnnouncement" :aria-label="t('telephony.queue.positionAnnouncement')" :disabled="locked" data-testid="telephony-queue-position" />
          </SharedSettingRow>
          <SharedSettingRow :label="t('telephony.queue.waitTimeAnnouncement')" :description="t('telephony.queue.waitTimeAnnouncementHint')">
            <USwitch v-model="form.waitTimeAnnouncement" :aria-label="t('telephony.queue.waitTimeAnnouncement')" :disabled="locked" data-testid="telephony-queue-wait-time" />
          </SharedSettingRow>
          <UAlert v-if="form.waitTimeAnnouncement" color="neutral" variant="subtle" icon="i-lucide-info" :title="t('telephony.queue.waitTimeMeasured')" :description="t('telephony.queue.waitTimeRequirements')" data-testid="telephony-queue-wait-time-help" />
          <UFormField v-if="form.positionAnnouncement || form.waitTimeAnnouncement" name="queue-position-seconds" :label="t('telephony.queue.positionAnnouncementSeconds')" :error="fieldErrors.positionAnnouncementSeconds">
            <UInputNumber v-model="form.positionAnnouncementSeconds" class="w-full" v-bind="rangeOf(options, 'positionAnnouncementSeconds')" :disabled="locked" data-testid="telephony-queue-position-seconds" />
          </UFormField>
        </div>
      </SharedFormSection>

      <SharedFormSection panel :title="t('telephony.queue.callbackTitle')" :description="t('telephony.queue.callbackHint')">
        <div class="grid gap-(--liwan-gap-card)">
          <UAlert v-if="!callbackAvailable" color="neutral" variant="subtle" :description="t('telephony.queue.callbackUnavailable')" />
          <SharedSettingRow :label="t('telephony.queue.callbackEnabled')" :description="t('telephony.queue.callbackConsentHint')">
            <USwitch v-model="form.callbackEnabled" :aria-label="t('telephony.queue.callbackEnabled')" :disabled="locked || (!callbackAvailable && !form.callbackEnabled)" data-testid="telephony-queue-callback-enabled" />
          </SharedSettingRow>
          <div v-if="form.callbackEnabled" class="liwan-auto-grid liwan-field-grid">
            <UFormField name="queue-callback-delay" :label="t('telephony.queue.callbackDelaySeconds')" :help="t('telephony.queue.callbackDelayHint')" :error="fieldErrors.callbackDelaySeconds">
              <UInputNumber v-model="form.callbackDelaySeconds" class="w-full" v-bind="rangeOf(options, 'callbackDelaySeconds')" :disabled="locked || !callbackAvailable" data-testid="telephony-queue-callback-delay" />
            </UFormField>
            <UFormField name="queue-callback-prompt" :label="t('telephony.queue.callbackPrompt')" required :error="fieldErrors.callbackPromptId">
              <USelect v-model="form.callbackPromptId" :items="promptItems" :placeholder="t('telephony.queue.callbackPromptRequired')" class="w-full" :disabled="locked || !callbackAvailable" data-testid="telephony-queue-callback-prompt" />
            </UFormField>
          </div>
          <UButton v-if="callbackAvailable" type="button" color="neutral" variant="link" :to="'/settings/apps/telephony/ivr'" :label="t('telephony.queue.callbackManagePrompts')" />
          <UAlert v-if="fieldErrors.callbackEnabled" role="alert" color="error" variant="subtle" :description="fieldErrors.callbackEnabled" />
        </div>
        </SharedFormSection>
      </div>

      <div v-show="!isStepped || props.activeStep === 'fallback'" class="grid gap-(--liwan-gap-card)" data-testid="telephony-queue-step-fallback">
        <SharedFormSection panel :title="t('telephony.queue.noAnswerTitle')" :description="t('telephony.queue.noAnswerHint')">
        <TelephonyDestinationField
          v-model="form.noAnswer"
          name="telephony-queue-no-answer"
          :label="t('telephony.queue.noAnswerDestination')"
          :types="options?.enums.destinationType ?? []"
          :announcements="options?.enums.announcement ?? []"
          :extensions="destinationExtensions"
          :queues="destinationQueues"
          :disabled="locked"
          :error="fieldErrors.noAnswerDestination"
        />
      </SharedFormSection>

      <SharedFormSection panel :title="t('telephony.queue.recordingTitle')">
        <UFormField name="queue-recording" :label="t('telephony.queue.recordingLabel')" :help="supportReason" :error="fieldErrors.recording">
          <SharedOptionCards
            :model-value="form.recording"
            :options="recordingOptions"
            :label="t('telephony.queue.recordingLabel')"
            :disabled="locked || supportLocked"
            data-testid="telephony-queue-recording"
            @update:model-value="form.recording = $event as TelephonyQueueRecording"
          />
        </UFormField>
        </SharedFormSection>
      </div>

      <SharedFormActions v-if="isStepped">
        <div class="flex flex-wrap items-center gap-2">
          <UButton
            v-if="props.activeStep === 'basics'"
            type="button"
            color="neutral"
            variant="outline"
            :to="backTo"
            :disabled="locked"
            :label="t('app.cancel')"
            data-testid="telephony-queue-cancel"
          />
          <template v-else>
            <UButton
              type="button"
              color="neutral"
              variant="outline"
              icon="i-lucide-arrow-left"
              :ui="{ leadingIcon: 'rtl:rotate-180' }"
              :disabled="locked"
              :label="t('states.previous')"
              data-testid="telephony-queue-prev"
              @click="emit('prev')"
            />
            <UButton
              type="button"
              color="neutral"
              variant="ghost"
              :to="backTo"
              :disabled="locked"
              :label="t('app.cancel')"
              data-testid="telephony-queue-cancel"
            />
          </template>
        </div>
        <div class="ms-auto flex flex-wrap items-center gap-2">
          <UButton
            v-if="props.activeStep !== 'fallback'"
            type="submit"
            color="primary"
            trailing-icon="i-lucide-arrow-right"
            :ui="{ trailingIcon: 'rtl:rotate-180' }"
            :disabled="locked"
            :label="t('states.next')"
            data-testid="telephony-queue-next"
          />
          <UButton
            v-else
            type="submit"
            color="primary"
            icon="i-lucide-check"
            :disabled="locked"
            :loading="submitting"
            :label="queue ? t('app.save') : t('telephony.queue.create')"
            data-testid="telephony-queue-submit"
          />
        </div>
      </SharedFormActions>
      <SharedFormActions v-else>
        <div class="ms-auto flex flex-wrap gap-2">
          <UButton type="button" color="neutral" variant="outline" :to="backTo" :disabled="locked" :label="t('app.cancel')" />
          <UButton type="submit" :disabled="locked" :loading="submitting" :label="queue ? t('app.save') : t('telephony.queue.create')" data-testid="telephony-queue-submit" />
        </div>
      </SharedFormActions>
    </form>
  </SharedPageState>
</template>
