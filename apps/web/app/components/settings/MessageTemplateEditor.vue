<script setup lang="ts">
import type {
  MessageTemplate,
  MessageTemplateChannel,
  MessageTemplateDraft,
  MessageTemplateLang,
  MessageTemplatePatch,
  SmsMetrics,
} from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'
import {
  computeSmsMetrics,
  findInvalidPlaceholders,
  hasLineBreak,
  messageTemplateErrorKey,
  renderTemplatePreview,
  useResetMessageTemplate,
  useTestMessageTemplate,
  useUpdateMessageTemplate,
} from '@/composables/settings/useMessageTemplates'

interface TemplateDraft {
  subject_ar: string
  subject_en: string
  body_ar: string
  body_en: string
  sms_ar: string
  sms_en: string
}

type DraftField = keyof TemplateDraft
type EditableChannel = 'email' | 'sms'
type ActiveField = 'subject' | 'body' | 'sms'

const LANGS: readonly MessageTemplateLang[] = ['ar', 'en']
const DRAFT_FIELDS: readonly DraftField[] = ['subject_ar', 'subject_en', 'body_ar', 'body_en', 'sms_ar', 'sms_en']

const props = defineProps<{
  template: MessageTemplate
  canEdit: boolean
  reloadTemplate: () => Promise<MessageTemplate>
}>()

const { t, locale } = useI18n()
const { me } = useMe()
const hydrated = useHydrated()
const toast = useToast()

const updateTemplate = useUpdateMessageTemplate(() => props.template.key)
const resetTemplate = useResetMessageTemplate(() => props.template.key)
const testTemplate = useTestMessageTemplate(() => props.template.key)

const isUiEn = computed(() => locale.value === 'en')
const editableChannels = computed<EditableChannel[]>(() =>
  props.template.channels.filter((ch): ch is EditableChannel => ch === 'email' || ch === 'sms'),
)
const hasEmail = computed(() => editableChannels.value.includes('email'))
const hasSms = computed(() => editableChannels.value.includes('sms'))

const activeChannel = ref<EditableChannel>(editableChannels.value[0] ?? 'email')
watch(editableChannels, (channels) => {
  if (channels.length && !channels.includes(activeChannel.value)) {
    activeChannel.value = channels[0]!
  }
})

const editLang = ref<MessageTemplateLang>(locale.value === 'en' ? 'en' : 'ar')
const activeField = ref<ActiveField>(activeChannel.value === 'sms' ? 'sms' : 'body')
const focusedFields = ref<Partial<Record<DraftField, boolean>>>({})
const editorRoot = useTemplateRef<HTMLElement>('editorRoot')
const fieldErrors = ref<Partial<Record<DraftField, string>>>({})
const pendingResetAdopted = ref<MessageTemplate | null>(null)

function readDraft(source: MessageTemplate): TemplateDraft {
  return {
    subject_ar: source.values.subject_ar,
    subject_en: source.values.subject_en,
    body_ar: source.values.body_ar,
    body_en: source.values.body_en,
    sms_ar: source.values.sms_ar,
    sms_en: source.values.sms_en,
  }
}

function compareDraft(values: TemplateDraft) {
  return {
    ...(hasEmail.value
      ? {
          subject_ar: values.subject_ar,
          subject_en: values.subject_en,
          body_ar: values.body_ar,
          body_en: values.body_en,
        }
      : {}),
    ...(hasSms.value
      ? {
          sms_ar: values.sms_ar,
          sms_en: values.sms_en,
        }
      : {}),
  }
}

const allowedVarKeys = computed(() => props.template.variables.map(variable => variable.key))

function isDraftField(value: string | undefined): value is DraftField {
  return typeof value === 'string' && (DRAFT_FIELDS as readonly string[]).includes(value)
}

function formatPlaceholder(key: string): string {
  return `{{${key}}}`
}

function formatUnknownPlaceholders(invalid: string[]): string {
  return t('settings.messageTemplates.validation.unknownPlaceholder', {
    placeholders: invalid.join(', '),
  })
}

function validateDraft(values: TemplateDraft, scope: 'all' | 'email' | 'sms' = 'all'): Partial<Record<DraftField, string>> {
  const errors: Partial<Record<DraftField, string>> = {}
  const checkEmail = (scope === 'all' || scope === 'email') && hasEmail.value
  const checkSms = (scope === 'all' || scope === 'sms') && hasSms.value

  if (checkEmail) {
    for (const lang of LANGS) {
      const subjectKey: DraftField = lang === 'ar' ? 'subject_ar' : 'subject_en'
      const bodyKey: DraftField = lang === 'ar' ? 'body_ar' : 'body_en'

      if (hasLineBreak(values[subjectKey])) {
        errors[subjectKey] = t('settings.messageTemplates.validation.subjectLineBreak')
      } else {
        const badSubject = findInvalidPlaceholders(values[subjectKey], allowedVarKeys.value)
        if (badSubject.length) errors[subjectKey] = formatUnknownPlaceholders(badSubject)
      }

      const badBody = findInvalidPlaceholders(values[bodyKey], allowedVarKeys.value)
      if (badBody.length) errors[bodyKey] = formatUnknownPlaceholders(badBody)
    }

    if (!values.subject_ar.trim() && !values.subject_en.trim()) {
      const msg = t('settings.messageTemplates.validation.emptyEmailSubject')
      errors.subject_ar ??= msg
      errors.subject_en ??= msg
    }
    if (!values.body_ar.trim() && !values.body_en.trim()) {
      const msg = t('settings.messageTemplates.validation.emptyEmailBody')
      errors.body_ar ??= msg
      errors.body_en ??= msg
    }
  }

  if (checkSms) {
    for (const lang of LANGS) {
      const smsKey: DraftField = lang === 'ar' ? 'sms_ar' : 'sms_en'
      const badSms = findInvalidPlaceholders(values[smsKey], allowedVarKeys.value)
      if (badSms.length) errors[smsKey] = formatUnknownPlaceholders(badSms)
    }
  }

  return errors
}

function revealField(field: DraftField) {
  if (field === 'sms_ar' || field === 'sms_en') {
    activeChannel.value = 'sms'
    activeField.value = 'sms'
  } else {
    activeChannel.value = 'email'
    activeField.value = field.startsWith('subject_') ? 'subject' : 'body'
  }
  editLang.value = field.endsWith('_en') ? 'en' : 'ar'
}

const { draft, state, save, revert: formRevert, reload: formReload } = useSettingsForm<MessageTemplate, TemplateDraft>({
  source: () => props.template,
  read: readDraft,
  compare: compareDraft,
  save: async (values, latest) => {
    fieldErrors.value = {}
    const errors = validateDraft(values, 'all')
    const errorEntries = Object.entries(errors) as [DraftField, string][]
    if (errorEntries.length) {
      fieldErrors.value = errors
      const visibleFields: DraftField[] = activeChannel.value === 'sms'
        ? [editLang.value === 'ar' ? 'sms_ar' : 'sms_en']
        : [
            editLang.value === 'ar' ? 'subject_ar' : 'subject_en',
            editLang.value === 'ar' ? 'body_ar' : 'body_en',
          ]
      if (!visibleFields.some(field => Boolean(errors[field]))) {
        revealField(errorEntries[0]![0])
      }
      const [firstField, firstMessage] = errorEntries[0]!
      throw new ApiError(422, 'invalid', firstMessage, firstField)
    }

    const patch: MessageTemplatePatch = { revision: latest.revision }
    if (hasEmail.value) {
      if (values.subject_ar !== latest.values.subject_ar) patch.subject_ar = values.subject_ar
      if (values.subject_en !== latest.values.subject_en) patch.subject_en = values.subject_en
      if (values.body_ar !== latest.values.body_ar) patch.body_ar = values.body_ar
      if (values.body_en !== latest.values.body_en) patch.body_en = values.body_en
    }
    if (hasSms.value) {
      if (values.sms_ar !== latest.values.sms_ar) patch.sms_ar = values.sms_ar
      if (values.sms_en !== latest.values.sms_en) patch.sms_en = values.sms_en
    }

    try {
      const saved = await updateTemplate.mutateAsync(patch)
      toast.add({ title: t('settings.messageTemplates.savedToast'), color: 'success' })
      return saved
    } catch (error) {
      if (error instanceof ApiError && error.status === 409 && error.code === 'conflict') {
        throw error
      }
      const localized = t(messageTemplateErrorKey(error))
      const field = error instanceof ApiError ? error.field : undefined
      if (isDraftField(field)) {
        fieldErrors.value = { [field]: localized }
        revealField(field)
      }
      const status = error instanceof ApiError ? error.status : 0
      const code = error instanceof ApiError ? error.code : 'http_error'
      throw new ApiError(status, code, localized, field)
    }
  },
  reload: async () => {
    if (pendingResetAdopted.value) {
      const restored = pendingResetAdopted.value
      pendingResetAdopted.value = null
      return restored
    }
    return props.reloadTemplate()
  },
})

function revert() {
  fieldErrors.value = {}
  formRevert()
}

async function reload() {
  fieldErrors.value = {}
  await formReload()
}

const locked = computed(
  () => !hydrated.value || !props.canEdit || state.value.saving || state.value.reloading || state.value.conflict,
)
const inputDir = computed<'rtl' | 'ltr'>(() => (editLang.value === 'ar' ? 'rtl' : 'ltr'))
const isAutoChannel = (ch: MessageTemplateChannel) => props.template.auto_channels.includes(ch)
const showManualSmsHint = computed(() => activeChannel.value === 'sms' && !isAutoChannel('sms'))

const currentSubjectKey = computed<'subject_ar' | 'subject_en'>(() => (editLang.value === 'ar' ? 'subject_ar' : 'subject_en'))
const currentBodyKey = computed<'body_ar' | 'body_en'>(() => (editLang.value === 'ar' ? 'body_ar' : 'body_en'))
const currentSmsKey = computed<'sms_ar' | 'sms_en'>(() => (editLang.value === 'ar' ? 'sms_ar' : 'sms_en'))

function clearFieldError(field: DraftField) {
  if (fieldErrors.value[field]) {
    delete fieldErrors.value[field]
  }
  if ((field === 'subject_ar' || field === 'subject_en') && draft.value[field].trim()) {
    const emptyMsg = t('settings.messageTemplates.validation.emptyEmailSubject')
    if (fieldErrors.value.subject_ar === emptyMsg) delete fieldErrors.value.subject_ar
    if (fieldErrors.value.subject_en === emptyMsg) delete fieldErrors.value.subject_en
  }
  if ((field === 'body_ar' || field === 'body_en') && draft.value[field].trim()) {
    const emptyMsg = t('settings.messageTemplates.validation.emptyEmailBody')
    if (fieldErrors.value.body_ar === emptyMsg) delete fieldErrors.value.body_ar
    if (fieldErrors.value.body_en === emptyMsg) delete fieldErrors.value.body_en
  }
}

const currentSubject = computed({
  get: () => draft.value[currentSubjectKey.value],
  set: (value: string) => {
    draft.value[currentSubjectKey.value] = value
    clearFieldError(currentSubjectKey.value)
  },
})

const currentBody = computed({
  get: () => draft.value[currentBodyKey.value],
  set: (value: string) => {
    draft.value[currentBodyKey.value] = value
    clearFieldError(currentBodyKey.value)
  },
})

const currentSms = computed({
  get: () => draft.value[currentSmsKey.value],
  set: (value: string) => {
    draft.value[currentSmsKey.value] = value
    clearFieldError(currentSmsKey.value)
  },
})

function selectChannel(channel: EditableChannel) {
  activeChannel.value = channel
  if (channel === 'sms') activeField.value = 'sms'
  else if (activeField.value === 'sms') activeField.value = 'body'
}

function markFocused(field: ActiveField, draftKey: DraftField) {
  activeField.value = field
  focusedFields.value[draftKey] = true
}

function activeDraftKey(): DraftField {
  if (activeChannel.value === 'sms') return currentSmsKey.value
  return activeField.value === 'subject' ? currentSubjectKey.value : currentBodyKey.value
}

function activeControlSelector(): string {
  if (activeChannel.value === 'sms') return '[data-testid="template-sms-input"]'
  return activeField.value === 'subject'
    ? '[data-testid="template-subject-input"]'
    : '[data-testid="template-body-input"]'
}

function resolveControlEl(selector: string): HTMLInputElement | HTMLTextAreaElement | null {
  const node = editorRoot.value?.querySelector(selector)
  if (!node) return null
  if (node instanceof HTMLInputElement || node instanceof HTMLTextAreaElement) return node
  return node.querySelector<HTMLInputElement | HTMLTextAreaElement>('input, textarea')
}

function insertVariable(varKey: string) {
  if (locked.value) return
  const placeholder = formatPlaceholder(varKey)
  const field = activeDraftKey()
  const current = draft.value[field]
  const el = resolveControlEl(activeControlSelector())
  const useSelection = Boolean(focusedFields.value[field] && el && typeof el.selectionStart === 'number')
  const start = useSelection && el ? (el.selectionStart ?? current.length) : current.length
  const end = useSelection && el ? (el.selectionEnd ?? current.length) : current.length
  draft.value[field] = `${current.slice(0, start)}${placeholder}${current.slice(end)}`
  clearFieldError(field)
  nextTick(() => {
    if (!el) return
    el.focus()
    const cursor = start + placeholder.length
    if (typeof el.setSelectionRange === 'function') {
      el.setSelectionRange(cursor, cursor)
    }
  })
}

const liveSubjectPreview = computed(() =>
  renderTemplatePreview(draft.value[currentSubjectKey.value], props.template.variables, editLang.value),
)
const liveBodyPreview = computed(() =>
  renderTemplatePreview(draft.value[currentBodyKey.value], props.template.variables, editLang.value),
)
const liveSmsPreview = computed(() =>
  renderTemplatePreview(draft.value[currentSmsKey.value], props.template.variables, editLang.value),
)
const liveSmsMetrics = computed<SmsMetrics>(() => computeSmsMetrics(liveSmsPreview.value))

const previewBodyParagraphs = computed<string[][]>(() => {
  const text = liveBodyPreview.value
  if (!text.trim()) return []
  return text
    .split(/\r?\n\s*\r?\n/)
    .filter(block => block.trim().length > 0)
    .map(block => block.replace(/^[\r\n]+|[\r\n]+$/g, '').split(/\r?\n/))
})

const previewSmsLines = computed<string[]>(() => {
  const text = liveSmsPreview.value
  if (!text.trim()) return []
  return text.split(/\r?\n/)
})

// Test send state (sends the unsaved draft without saving first).
const userEmail = computed(() => (me.value?.email ?? '').trim())
const testPhone = ref('')
const testPhoneError = ref('')
const testFeedback = ref<{ tone: 'success' | 'error'; text: string } | null>(null)
const testBusy = computed(() => !hydrated.value || !props.canEdit || testTemplate.isPending.value)

function buildTestDraftPayload(): MessageTemplateDraft {
  return {
    ...(hasEmail.value
      ? {
          subject_ar: draft.value.subject_ar,
          subject_en: draft.value.subject_en,
          body_ar: draft.value.body_ar,
          body_en: draft.value.body_en,
        }
      : {}),
    ...(hasSms.value
      ? {
          sms_ar: draft.value.sms_ar,
          sms_en: draft.value.sms_en,
        }
      : {}),
  }
}

async function sendTestEmail() {
  if (testBusy.value || !userEmail.value) return
  testFeedback.value = null
  const errors = validateDraft(draft.value, 'email')
  const firstEntry = (Object.entries(errors) as [DraftField, string][])[0]
  if (firstEntry) {
    fieldErrors.value = { ...fieldErrors.value, ...errors }
    testFeedback.value = { tone: 'error', text: firstEntry[1] }
    return
  }
  try {
    await testTemplate.mutateAsync({
      channel: 'email',
      lang: editLang.value,
      draft: buildTestDraftPayload(),
    })
    testFeedback.value = {
      tone: 'success',
      text: t('settings.messageTemplates.test.emailSent'),
    }
  } catch (error) {
    testFeedback.value = {
      tone: 'error',
      text: t(messageTemplateErrorKey(error)),
    }
  }
}

async function sendTestSms() {
  if (testBusy.value) return
  testFeedback.value = null
  testPhoneError.value = ''
  const phone = testPhone.value.trim()
  if (!phone) {
    testPhoneError.value = t('settings.messageTemplates.validation.phoneRequired')
    return
  }
  if (!draft.value.sms_ar.trim() && !draft.value.sms_en.trim()) {
    testFeedback.value = {
      tone: 'error',
      text: t('settings.messageTemplates.validation.emptySmsBody'),
    }
    return
  }
  const errors = validateDraft(draft.value, 'sms')
  const firstEntry = (Object.entries(errors) as [DraftField, string][])[0]
  if (firstEntry) {
    fieldErrors.value = { ...fieldErrors.value, ...errors }
    testFeedback.value = { tone: 'error', text: firstEntry[1] }
    return
  }
  try {
    await testTemplate.mutateAsync({
      channel: 'sms',
      lang: editLang.value,
      to: phone,
      draft: buildTestDraftPayload(),
    })
    testFeedback.value = {
      tone: 'success',
      text: t('settings.messageTemplates.test.smsSent'),
    }
  } catch (error) {
    testFeedback.value = {
      tone: 'error',
      text: t(messageTemplateErrorKey(error)),
    }
  }
}

// Inline confirmation for reset to default (no modal).
const confirmingReset = ref(false)
const resetError = ref('')

function openResetConfirm() {
  resetError.value = ''
  confirmingReset.value = true
}

function cancelResetConfirm() {
  confirmingReset.value = false
  resetError.value = ''
}

function onResetEscape(event: KeyboardEvent) {
  if (event.key !== 'Escape' || event.isComposing) return
  event.preventDefault()
  event.stopPropagation()
  cancelResetConfirm()
}

async function confirmReset() {
  if (!hydrated.value || !props.canEdit || resetTemplate.isPending.value) return
  resetError.value = ''
  try {
    const restored = await resetTemplate.mutateAsync({ revision: props.template.revision })
    pendingResetAdopted.value = restored
    await reload()
    confirmingReset.value = false
    toast.add({ title: t('settings.messageTemplates.reset.doneToast'), color: 'success' })
  } catch (error) {
    resetError.value = t(messageTemplateErrorKey(error))
  }
}
</script>

<template>
  <div ref="editorRoot" class="grid gap-(--liwan-gap-section)">
    <SharedSettingsCard
      id="editor"
      v-bind="state"
      :title="isUiEn ? props.template.title_en : props.template.title_ar"
      :description="isUiEn ? props.template.description_en : props.template.description_ar"
      :can-edit="props.canEdit"
      data-testid="message-template-editor"
      @save="save"
      @revert="revert"
      @reload="reload"
    >
      <template #actions>
        <SharedStatusBadge
          :tone="props.template.is_customized ? 'info' : 'neutral'"
          :label="t(props.template.is_customized ? 'settings.messageTemplates.customized' : 'settings.messageTemplates.default')"
        />
      </template>

      <div class="grid gap-(--liwan-gap-card) lg:grid-cols-12">
        <!-- Start column: controls, variable chips, and inputs -->
        <div class="grid min-w-0 content-start gap-4 lg:col-span-7">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div
              role="group"
              :aria-label="t('settings.messageTemplates.test.channelLabel')"
              class="inline-flex flex-wrap items-center gap-1 rounded-control bg-elevated p-1"
            >
              <UButton
                v-for="ch in editableChannels"
                :key="ch"
                type="button"
                size="sm"
                color="neutral"
                variant="ghost"
                :icon="ch === 'email' ? 'i-lucide-mail' : 'i-lucide-message-square-text'"
                :aria-pressed="activeChannel === ch"
                :disabled="!hydrated"
                class="rounded-inner"
                :class="activeChannel === ch ? 'bg-default font-semibold text-highlighted ring ring-default hover:bg-default' : 'text-muted'"
                :data-testid="`template-channel-${ch}`"
                @click="selectChannel(ch)"
              >
                <span>{{ t(`settings.messageTemplates.channels.${ch}`) }}</span>
                <UBadge
                  v-if="isAutoChannel(ch)"
                  color="info"
                  variant="subtle"
                  size="xs"
                  :label="t('settings.messageTemplates.channels.autoBadge')"
                />
              </UButton>
            </div>

            <div
              role="group"
              :aria-label="t('settings.messageTemplates.test.langLabel')"
              class="inline-flex items-center gap-1 rounded-control bg-elevated p-1"
            >
              <UButton
                v-for="lang in LANGS"
                :key="lang"
                type="button"
                size="sm"
                color="neutral"
                variant="ghost"
                :aria-pressed="editLang === lang"
                :disabled="!hydrated"
                class="rounded-inner"
                :class="editLang === lang ? 'bg-default font-semibold text-highlighted ring ring-default hover:bg-default' : 'text-muted'"
                :data-testid="`template-lang-${lang}`"
                @click="editLang = lang"
              >
                {{ t(`settings.messageTemplates.lang.${lang}`) }}
              </UButton>
            </div>
          </div>

          <UAlert
            v-if="showManualSmsHint"
            color="info"
            variant="subtle"
            icon="i-lucide-info"
            :description="t('settings.messageTemplates.channels.manualSmsHint')"
            data-testid="template-manual-sms-hint"
          />

          <div
            v-if="props.template.variables.length"
            class="grid gap-2 rounded-control border border-default bg-elevated/30 p-3"
          >
            <div class="grid gap-0.5">
              <p class="text-xs font-semibold text-highlighted">
                {{ t('settings.messageTemplates.variables.title') }}
              </p>
              <p class="text-xs text-muted">
                {{ t('settings.messageTemplates.variables.hint') }}
              </p>
            </div>
            <div class="flex flex-wrap gap-1.5">
              <UButton
                v-for="variable in props.template.variables"
                :key="variable.key"
                type="button"
                size="xs"
                color="neutral"
                variant="outline"
                :disabled="locked"
                :aria-label="t('settings.messageTemplates.variables.insertAria', { label: isUiEn ? variable.label_en : variable.label_ar })"
                :data-testid="`template-var-${variable.key}`"
                @click="insertVariable(variable.key)"
              >
                <span>{{ isUiEn ? variable.label_en : variable.label_ar }}</span>
                <code dir="ltr" class="text-xs text-muted">{{ formatPlaceholder(variable.key) }}</code>
              </UButton>
            </div>
          </div>

          <template v-if="activeChannel === 'email'">
            <UFormField
              :name="currentSubjectKey"
              :label="t(editLang === 'ar' ? 'settings.messageTemplates.fields.subjectAr' : 'settings.messageTemplates.fields.subjectEn')"
              :error="fieldErrors[currentSubjectKey]"
            >
              <UInput
                v-model="currentSubject"
                class="w-full"
                :dir="inputDir"
                maxlength="200"
                :placeholder="t('settings.messageTemplates.fields.subjectPlaceholder')"
                :disabled="locked"
                data-testid="template-subject-input"
                @focus="markFocused('subject', currentSubjectKey)"
              />
            </UFormField>

            <UFormField
              :name="currentBodyKey"
              :label="t(editLang === 'ar' ? 'settings.messageTemplates.fields.bodyAr' : 'settings.messageTemplates.fields.bodyEn')"
              :error="fieldErrors[currentBodyKey]"
            >
              <UTextarea
                v-model="currentBody"
                class="w-full"
                :dir="inputDir"
                maxlength="4000"
                :rows="7"
                :placeholder="t('settings.messageTemplates.fields.bodyPlaceholder')"
                :disabled="locked"
                data-testid="template-body-input"
                @focus="markFocused('body', currentBodyKey)"
              />
            </UFormField>
          </template>

          <template v-else-if="activeChannel === 'sms'">
            <UFormField
              :name="currentSmsKey"
              :label="t(editLang === 'ar' ? 'settings.messageTemplates.fields.smsAr' : 'settings.messageTemplates.fields.smsEn')"
              :error="fieldErrors[currentSmsKey]"
            >
              <UTextarea
                v-model="currentSms"
                class="w-full"
                :dir="inputDir"
                maxlength="1000"
                :rows="5"
                :placeholder="t('settings.messageTemplates.fields.smsPlaceholder')"
                :disabled="locked"
                data-testid="template-sms-input"
                @focus="markFocused('sms', currentSmsKey)"
              />
            </UFormField>

            <div
              class="flex flex-wrap items-center gap-2 rounded-control border border-default bg-elevated/30 px-3 py-2 text-xs text-muted"
              data-testid="template-sms-metrics"
            >
              <UBadge
                color="neutral"
                variant="subtle"
                size="xs"
                :label="t(liveSmsMetrics.encoding === 'ucs2' ? 'settings.messageTemplates.sms.encodingUcs2' : 'settings.messageTemplates.sms.encodingGsm7')"
              />
              <span>
                {{
                  t('settings.messageTemplates.sms.counter', {
                    chars: liveSmsMetrics.chars,
                    segments: liveSmsMetrics.segments,
                    perSegment: liveSmsMetrics.per_segment,
                  })
                }}
              </span>
              <UBadge
                v-if="liveSmsMetrics.segments > 1"
                color="warning"
                variant="subtle"
                size="xs"
                :label="t('settings.messageTemplates.sms.multiSegmentWarning', { segments: liveSmsMetrics.segments })"
              />
            </div>
          </template>
        </div>

        <!-- End column: live rendered preview (strictly text-only, zero v-html) -->
        <div class="min-w-0 lg:col-span-5">
          <div
            class="grid gap-3 rounded-card border border-default bg-elevated/40 p-4"
            data-testid="template-live-preview"
          >
            <div class="grid gap-0.5">
              <h3 class="text-sm font-semibold text-highlighted">
                {{ t('settings.messageTemplates.preview.title') }}
              </h3>
              <p class="text-xs text-muted">
                {{ t(activeChannel === 'email' ? 'settings.messageTemplates.preview.emailHint' : 'settings.messageTemplates.preview.smsHint') }}
              </p>
            </div>

            <div v-if="activeChannel === 'email'" class="grid gap-3 rounded-control border border-default bg-default p-4">
              <div class="grid gap-1 border-b border-default pb-3 text-xs text-muted">
                <p>
                  <span class="font-medium text-highlighted">{{ t('settings.messageTemplates.preview.fromLabel') }}:</span>
                  <span> {{ me?.company?.name ?? '' }}</span>
                </p>
                <p
                  :dir="inputDir"
                  class="text-sm font-semibold"
                  :class="liveSubjectPreview.trim() ? 'text-highlighted' : 'text-muted'"
                  data-testid="template-preview-subject"
                >
                  {{ liveSubjectPreview.trim() || t('settings.messageTemplates.preview.emptySubject') }}
                </p>
              </div>

              <div
                v-if="previewBodyParagraphs.length"
                :dir="inputDir"
                class="grid gap-2 text-sm leading-6 text-default"
                data-testid="template-preview-body"
              >
                <p v-for="(lines, pIdx) in previewBodyParagraphs" :key="pIdx" class="break-words">
                  <template v-for="(line, lIdx) in lines" :key="lIdx">
                    <br v-if="lIdx > 0">
                    {{ line }}
                  </template>
                </p>
              </div>
              <p v-else :dir="inputDir" class="text-sm text-muted" data-testid="template-preview-body">
                {{ t('settings.messageTemplates.preview.emptyBody') }}
              </p>
            </div>

            <div v-else class="grid gap-2">
              <div
                :dir="inputDir"
                class="rounded-card border border-default bg-default p-3.5 text-sm leading-6"
                :class="previewSmsLines.length ? 'text-default' : 'text-muted'"
                data-testid="template-preview-sms"
              >
                <template v-if="previewSmsLines.length">
                  <p class="break-words">
                    <template v-for="(line, idx) in previewSmsLines" :key="idx">
                      <br v-if="idx > 0">
                      {{ line }}
                    </template>
                  </p>
                </template>
                <template v-else>
                  {{ t('settings.messageTemplates.preview.emptyBody') }}
                </template>
              </div>
              <p class="text-xs text-muted">
                {{
                  t('settings.messageTemplates.sms.counter', {
                    chars: liveSmsMetrics.chars,
                    segments: liveSmsMetrics.segments,
                    perSegment: liveSmsMetrics.per_segment,
                  })
                }}
              </p>
            </div>
          </div>
        </div>
      </div>
    </SharedSettingsCard>

    <!-- Test send section (sends unsaved draft) -->
    <SharedRecordSection
      id="test"
      variant="panel"
      class="liwan-settings-anchor"
      :title="t('settings.messageTemplates.test.title')"
      :description="t('settings.messageTemplates.test.description')"
      data-testid="template-test-section"
    >
      <div class="grid gap-4 text-start">
        <div v-if="hasEmail" class="flex flex-wrap items-center justify-between gap-3 rounded-control border border-default p-3">
          <div class="grid min-w-0 gap-0.5">
            <p class="text-sm font-medium text-highlighted">
              {{ t('settings.messageTemplates.channels.email') }}
            </p>
            <p v-if="userEmail" class="text-xs text-muted">
              {{ t('settings.messageTemplates.test.emailRecipientHint') }}
              <span class="ms-1 font-medium text-highlighted"><bdi dir="ltr">{{ userEmail }}</bdi></span>
            </p>
            <p v-else class="text-xs text-muted">
              {{ t('settings.messageTemplates.test.emailMissing') }}
            </p>
          </div>
          <UButton
            type="button"
            color="neutral"
            variant="outline"
            icon="i-lucide-send"
            :loading="testTemplate.isPending.value"
            :disabled="testBusy || !userEmail"
            :label="testTemplate.isPending.value ? t('settings.messageTemplates.test.sending') : t('settings.messageTemplates.test.sendEmail')"
            data-testid="template-test-send-email"
            @click="sendTestEmail"
          />
        </div>

        <div v-if="hasSms" class="grid gap-3 rounded-control border border-default p-3">
          <div class="flex flex-wrap items-end gap-3">
            <UFormField
              name="test-sms-phone"
              class="min-w-0 flex-1"
              :label="t('settings.messageTemplates.test.phoneLabel')"
              :error="testPhoneError"
            >
              <UInput
                v-model="testPhone"
                type="tel"
                dir="ltr"
                autocomplete="tel"
                class="w-full"
                :placeholder="t('settings.messageTemplates.test.phonePlaceholder')"
                :disabled="testBusy"
                data-testid="template-test-phone"
                @update:model-value="testPhoneError = ''"
              />
            </UFormField>
            <UButton
              type="button"
              color="neutral"
              variant="outline"
              icon="i-lucide-send"
              :loading="testTemplate.isPending.value"
              :disabled="testBusy"
              :label="testTemplate.isPending.value ? t('settings.messageTemplates.test.sending') : t('settings.messageTemplates.test.sendSms')"
              data-testid="template-test-send-sms"
              @click="sendTestSms"
            />
          </div>
        </div>

        <UAlert
          v-if="testFeedback"
          :role="testFeedback.tone === 'error' ? 'alert' : 'status'"
          :color="testFeedback.tone === 'success' ? 'success' : 'error'"
          variant="subtle"
          :title="testFeedback.text"
          data-testid="template-test-feedback"
        />
      </div>
    </SharedRecordSection>

    <!-- Reset to default section (inline confirmation, no modal) -->
    <SharedRecordSection
      v-if="props.template.is_customized && props.canEdit"
      id="reset"
      variant="panel"
      class="liwan-settings-anchor"
      :title="t('settings.messageTemplates.reset.title')"
      :description="t('settings.messageTemplates.reset.description')"
      data-testid="template-reset-section"
    >
      <div class="grid gap-3 text-start">
        <div v-if="!confirmingReset">
          <UButton
            type="button"
            color="error"
            variant="outline"
            icon="i-lucide-rotate-ccw"
            :disabled="!hydrated || resetTemplate.isPending.value"
            :label="t('settings.messageTemplates.reset.action')"
            data-testid="template-reset-trigger"
            @click="openResetConfirm"
          />
        </div>

        <UAlert
          v-else
          role="alert"
          color="warning"
          variant="subtle"
          :title="t('settings.messageTemplates.reset.title')"
          :description="t('settings.messageTemplates.reset.confirmMessage')"
          @keydown.capture="onResetEscape"
        >
          <template #actions>
            <div class="flex w-full flex-wrap justify-end gap-2">
              <UButton
                type="button"
                color="neutral"
                variant="outline"
                :disabled="!hydrated || resetTemplate.isPending.value"
                :label="t('settings.messageTemplates.reset.cancelAction')"
                data-testid="template-reset-cancel"
                @click="cancelResetConfirm"
              />
              <UButton
                type="button"
                color="error"
                :loading="resetTemplate.isPending.value"
                :disabled="!hydrated || resetTemplate.isPending.value"
                :label="t('settings.messageTemplates.reset.confirmAction')"
                data-testid="template-reset-confirm"
                @click="confirmReset"
              />
            </div>
          </template>
        </UAlert>

        <UAlert
          v-if="resetError"
          role="alert"
          color="error"
          variant="subtle"
          :title="resetError"
          data-testid="template-reset-error"
        />
      </div>
    </SharedRecordSection>
  </div>
</template>
