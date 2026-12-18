<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import type { HrExpenseClaim, HrExpenseClaimAction } from '@liwan/contracts'

// The actions of one claim. The buttons are exactly the claim's `allowed_actions` (the server decides who may do what,
// and `post` and `pay` exist only with the finance bridge). Each step asks inline first, and every step stays pending
// until the server answers. Refusing asks for the reason, which the server keeps; posting shows the page's
// `post-preview` slot above its confirmation; paying opens the page's `payment-form` slot, which is its own confirmation.
type Step = Exclude<HrExpenseClaimAction, 'edit'>
const STEPS: Step[] = ['submit', 'approve', 'refuse', 'post', 'pay', 'withdraw', 'cancel']
const ICONS: Record<Step, string> = {
  submit: 'i-lucide-send', approve: 'i-lucide-badge-check', refuse: 'i-lucide-x', post: 'i-lucide-book-check',
  pay: 'i-lucide-banknote', withdraw: 'i-lucide-undo-2', cancel: 'i-lucide-ban',
}
const COLORS = { submit: 'primary', approve: 'primary', post: 'primary', refuse: 'error', cancel: 'error', withdraw: 'warning' } as const

const props = defineProps<{
  claim: HrExpenseClaim
  editTo: RouteLocationRaw
  /** The step in flight, or null. */
  pending: Step | null
  /** False while the posting preview is not shown yet (loading or refused): posting then waits. */
  postReady?: boolean
}>()
const emit = defineEmits<{ step: [step: 'submit' | 'withdraw' | 'cancel' | 'approve' | 'post']; refuse: [reason: string] }>()
/** The step the user is being asked to confirm; the page reads it to load the posting preview only when it is shown. */
const confirming = defineModel<Step | null>('confirming', { default: null })

const { t } = useI18n()
const hydrated = useHydrated()
const reason = ref('')

const allowed = (action: HrExpenseClaimAction) => props.claim.allowed_actions.includes(action)
const busy = computed(() => !hydrated.value || props.pending !== null)
const visible = computed(() => allowed('edit') || STEPS.some(allowed))
const missingReason = computed(() => confirming.value === 'refuse' && !reason.value.trim())

// The answer of the server closes every confirmation but post and pay: a refusal is shown by the page above, and these
// two stay open to be retried until the claim moves on (their button is no longer in `allowed_actions`).
watch(() => props.pending, (now, was) => {
  if (was && !now && was !== 'post' && was !== 'pay') confirming.value = null
})
watch(confirming, () => { reason.value = '' })

function onConfirm() {
  const step = confirming.value
  if (!step || step === 'pay') return
  if (step === 'refuse') {
    if (!missingReason.value) emit('refuse', reason.value.trim())
    return
  }
  emit('step', step)
}
</script>

<template>
  <div v-if="visible" class="grid gap-3" data-testid="hr-expense-actions">
    <div class="flex flex-wrap items-center gap-2">
      <UButton v-if="allowed('edit')" color="neutral" variant="outline" icon="i-lucide-pencil" :to="props.editTo" :disabled="busy" :label="t('hrExpenses.actions.edit')" data-testid="hr-expense-edit" />
      <UButton
        v-for="step in STEPS.filter(allowed)"
        :key="step"
        :color="step === 'withdraw' || step === 'cancel' || step === 'refuse' ? 'neutral' : 'primary'"
        :variant="step === 'withdraw' || step === 'cancel' || step === 'refuse' ? 'outline' : 'solid'"
        :icon="ICONS[step]"
        :disabled="busy"
        :label="t(`hrExpenses.actions.${step}`)"
        :data-testid="`hr-expense-${step}`"
        @click="confirming = step"
      />
    </div>
    <div v-if="confirming === 'post' && allowed('post')" class="grid gap-3">
      <slot name="post-preview" />
      <SharedInlineConfirm
        color="primary"
        :title="t('hrExpenses.actions.postTitle')"
        :description="t('hrExpenses.actions.postHint')"
        :confirm-label="t('hrExpenses.actions.post')"
        :disabled="props.postReady === false"
        :pending="props.pending === 'post'"
        @confirm="emit('step', 'post')"
        @cancel="confirming = null"
      />
    </div>
    <slot v-else-if="confirming === 'pay' && allowed('pay')" name="payment-form" :close="() => { confirming = null }" />
    <SharedInlineConfirm
      v-else-if="confirming && confirming !== 'pay' && allowed(confirming)"
      :color="COLORS[confirming]"
      :title="t(`hrExpenses.actions.${confirming}Title`)"
      :description="t(`hrExpenses.actions.${confirming}Hint`)"
      :confirm-label="t(`hrExpenses.actions.${confirming}`)"
      :pending="props.pending === confirming"
      :disabled="missingReason"
      data-testid="hr-expense-confirm"
      @confirm="onConfirm"
      @cancel="confirming = null"
    >
      <UFormField v-if="confirming === 'refuse'" :label="t('hrExpenses.actions.refuseReason')" for="hr-expense-refuse-reason" class="mt-2">
        <UTextarea id="hr-expense-refuse-reason" v-model="reason" class="w-full" :rows="2" :disabled="props.pending !== null" data-testid="hr-expense-refuse-reason" />
      </UFormField>
    </SharedInlineConfirm>
  </div>
</template>
