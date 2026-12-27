<script setup lang="ts">
import { CUSTOMER_PRIVACY_REASON_MAX, type CustomerErase } from '@liwan/contracts'
import { localIsoDay } from '@liwan/ui/app/utils/formatDate'
import { focusFormField } from '@liwan/ui/app/utils/formErrors'

// The last step of an erase, inline under the review (SharedInlineConfirm, DESIGN.md section 5): the reason, the
// customer's name typed exactly and, when it was not today, the day the request was received. The button stays off until
// the name matches; the server compares it again. An empty day is not sent, so the server applies the company's own.
const props = defineProps<{ customerName: string; pending?: boolean; nameRefused?: boolean; reasonRefused?: boolean; receivedRefused?: boolean }>()
const emit = defineEmits<{ confirm: [value: Omit<CustomerErase, 'token'>]; cancel: [] }>()
const { t } = useI18n()
const reason = ref('')
const confirmation = ref('')
const receivedOn = ref<string | null>(null)
// The latest day the calendar offers: the browser's own, known only after mount so the server render never states one.
const today = ref<string | null>(null)
onMounted(() => { today.value = localIsoDay() })
const receivedError = computed(() => props.receivedRefused ? t('customers.privacy.erase.confirm.receivedLater') : undefined)
const reasonText = computed(() => reason.value.trim())
const nameMatches = computed(() => confirmation.value === props.customerName)
// A name still being typed is not an error: the mismatch shows once the typed text is as long as the name.
const nameError = computed(() => props.nameRefused || (confirmation.value.length >= props.customerName.length && !nameMatches.value)
  ? t('customers.privacy.erase.confirm.nameWrong', { name: props.customerName })
  : undefined)
const reasonError = computed(() => props.reasonRefused ? t('customers.privacy.reasonRefused', { max: CUSTOMER_PRIVACY_REASON_MAX }) : undefined)
// A server refusal ends a request whose button held the focus while loading, so the focus is nowhere: once the fields
// are enabled again it moves to the refused one.
const fields = useTemplateRef<HTMLElement>('fields')
const refusedField = computed(() => {
  if (props.pending) return null
  if (props.reasonRefused) return 'reason'
  if (props.nameRefused) return 'confirmation'
  return props.receivedRefused ? 'received' : null
})
watch(refusedField, async (field) => {
  if (!field) return
  await nextTick()
  if (fields.value) focusFormField(fields.value, field)
}, { flush: 'post' })
function submit() {
  if (!nameMatches.value || !reasonText.value) return
  emit('confirm', { reason: reasonText.value, confirmation: confirmation.value, ...(receivedOn.value ? { received_on: receivedOn.value } : {}) })
}
</script>

<template>
  <SharedInlineConfirm
    :title="t('customers.privacy.erase.confirm.title')"
    :description="t('customers.privacy.erase.confirm.description')"
    :confirm-label="t('customers.privacy.erase.confirm.action')"
    :cancel-label="t('customers.privacy.erase.confirm.cancel')"
    :pending="props.pending"
    :disabled="!nameMatches || !reasonText"
    @confirm="submit"
    @cancel="emit('cancel')"
  >
    <div ref="fields" class="mt-3 space-y-3">
      <UFormField data-field="reason" :label="t('customers.privacy.reasonLabel')" :hint="t('customers.privacy.reasonHint', { max: CUSTOMER_PRIVACY_REASON_MAX })" :error="reasonError" required>
        <UTextarea v-model="reason" class="w-full" :rows="2" :maxlength="CUSTOMER_PRIVACY_REASON_MAX" :disabled="props.pending" data-testid="customer-erase-reason" />
      </UFormField>
      <UFormField data-field="confirmation" :label="t('customers.privacy.erase.confirm.nameLabel')" :hint="t('customers.privacy.erase.confirm.nameHint', { name: props.customerName })" :error="nameError" required>
        <UInput v-model="confirmation" class="w-full" autocomplete="off" :disabled="props.pending" data-testid="customer-erase-name" />
      </UFormField>
      <!-- The error takes the help's place, and a help that is still passed stays named in aria-describedby. -->
      <UFormField data-field="received" :label="t('customers.privacy.erase.confirm.receivedLabel')" :help="receivedError ? undefined : t('customers.privacy.erase.confirm.receivedHint')" :error="receivedError">
        <SharedDateField v-model="receivedOn" :max-value="today" :disabled="props.pending" :aria-label="t('customers.privacy.erase.confirm.receivedLabel')" data-testid="customer-erase-received" />
      </UFormField>
    </div>
  </SharedInlineConfirm>
</template>
