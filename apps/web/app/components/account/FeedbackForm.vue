<script setup lang="ts">
import { HelpdeskRequestSchema, type RequestTypeCode } from '@liwan/contracts'
import { useHelpdeskRequest } from '@/composables/useHelpdeskRequest'
import FeedbackReceipt from '@/components/account/FeedbackReceipt.vue'

// A signed-in user's feedback or problem report to the product team. Two kinds only; the other request kinds belong to
// the subscription pages. The server derives who is writing, so the form holds no identity. The reply replaces the form,
// and what was typed is guarded against an accidental departure until it is sent.
const SUBJECT_MAX = 200
const BODY_MAX = 5000
const KINDS = ['feedback', 'issue'] as const satisfies readonly RequestTypeCode[]

const { t } = useI18n()
const hydrated = useHydrated()
const request = useHelpdeskRequest()

const type = ref<(typeof KINDS)[number]>('feedback')
const subject = ref('')
const body = ref('')

const typeItems = computed(() => KINDS.map(value => ({ value, label: t(`account.feedback.types.${value}`) })))
const used = (value: string) => [...value].length
// The same character rule and bounds as the server, from the contract itself.
const fieldError = (value: string, schema: typeof HelpdeskRequestSchema.shape.subject, required: string, invalid: string) => {
  if (!value.trim()) return required
  return schema.safeParse(value).success ? undefined : invalid
}
const subjectError = computed(() => fieldError(subject.value, HelpdeskRequestSchema.shape.subject, t('account.feedback.subjectRequired'), t('account.feedback.subjectInvalid')))
const bodyError = computed(() => fieldError(body.value, HelpdeskRequestSchema.shape.body, t('account.feedback.bodyRequired'), t('account.feedback.bodyInvalid')))
const counter = (value: string, max: number) => `\u2066${t('account.feedback.counter', { used: used(value), max })}\u2069`

const busy = computed(() => !hydrated.value || request.pending.value)
const canSend = computed(() => !busy.value && !subjectError.value && !bodyError.value)
const dirty = computed(() => !request.answer.value && Boolean(subject.value.trim() || body.value.trim()))

async function send() {
  if (!canSend.value) return
  await request.submit({ type: type.value, subject: subject.value.trim(), body: body.value.trim() })
}

function another() {
  request.reset()
  type.value = 'feedback'
  subject.value = ''
  body.value = ''
}
</script>

<template>
  <FeedbackReceipt v-if="request.answer.value" :answer="request.answer.value" @again="another" />
  <form v-else class="liwan-form" novalidate data-testid="feedback-form" @submit.prevent="send">
    <SharedUnsavedChanges :dirty="dirty" />
    <UAlert v-if="request.errorMessage.value" role="alert" color="error" variant="subtle" :title="request.errorMessage.value" data-testid="feedback-error" />
    <SharedFormSection panel>
      <div class="grid gap-4">
        <SharedFormField :label="t('account.feedback.type')" name="feedback-type">
          <SharedSegmentedControl v-model="type" :items="typeItems" :label="t('account.feedback.type')" :disabled="busy" data-testid="feedback-type" />
        </SharedFormField>
        <SharedFormField :label="t('account.feedback.subject')" name="feedback-subject" required :error="subjectError">
          <UInput v-model="subject" class="w-full" :maxlength="SUBJECT_MAX" :disabled="busy" data-testid="feedback-subject" />
          <p class="mt-1 text-end text-xs text-muted" data-testid="feedback-subject-counter">{{ counter(subject, SUBJECT_MAX) }}</p>
        </SharedFormField>
        <SharedFormField :label="t('account.feedback.body')" name="feedback-body" required :error="bodyError">
          <UTextarea v-model="body" class="w-full" :rows="8" :maxlength="BODY_MAX" :disabled="busy" data-testid="feedback-body" />
          <p class="mt-1 text-end text-xs text-muted" data-testid="feedback-body-counter">{{ counter(body, BODY_MAX) }}</p>
        </SharedFormField>
      </div>
    </SharedFormSection>
    <SharedFormActions>
      <div class="ms-auto flex flex-wrap items-center gap-2">
        <UButton type="submit" :disabled="!canSend" :loading="request.pending.value" :label="t('account.feedback.submit')" data-testid="feedback-submit" />
      </div>
    </SharedFormActions>
  </form>
</template>
