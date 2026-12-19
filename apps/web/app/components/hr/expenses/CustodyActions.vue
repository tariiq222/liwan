<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import type { HrCustody, HrCustodyAction } from '@liwan/contracts'

// The actions of one custody. The buttons are exactly the custody's `allowed_actions` (issue, return and close exist
// only with the finance bridge). Issuing and returning move money, so each opens the page's own form slot, which is
// its confirmation; closing (only at a zero balance) and cancelling a draft ask inline first.
type Step = Exclude<HrCustodyAction, 'edit'>
const STEPS: Step[] = ['issue', 'return', 'close', 'cancel']
const ICONS: Record<Step, string> = { issue: 'i-lucide-hand-coins', return: 'i-lucide-undo-2', close: 'i-lucide-lock', cancel: 'i-lucide-ban' }

const props = defineProps<{
  custody: HrCustody
  editTo: RouteLocationRaw
  /** The step in flight, or null. */
  pending: Step | null
}>()
const emit = defineEmits<{ close: []; cancel: [] }>()
/** The step the user is being asked to confirm. */
const confirming = defineModel<Step | null>('confirming', { default: null })

const { t } = useI18n()
const hydrated = useHydrated()

const allowed = (action: HrCustodyAction) => props.custody.allowed_actions.includes(action)
const busy = computed(() => !hydrated.value || props.pending !== null)
const visible = computed(() => allowed('edit') || STEPS.some(allowed))

// The answer of the server closes close and cancel whatever it is (a refusal is shown by the page above); issue and
// return stay open to be retried until the custody moves on.
watch(() => props.pending, (now, was) => {
  if (was && !now && was !== 'issue' && was !== 'return') confirming.value = null
})
</script>

<template>
  <div v-if="visible" class="grid gap-3" data-testid="hr-custody-actions">
    <div class="flex flex-wrap items-center gap-2">
      <UButton v-if="allowed('edit')" color="neutral" variant="outline" icon="i-lucide-pencil" :to="props.editTo" :disabled="busy" :label="t('hrExpenses.custody.actions.edit')" data-testid="hr-custody-edit" />
      <UButton
        v-for="step in STEPS.filter(allowed)"
        :key="step"
        :color="step === 'cancel' || step === 'close' ? 'neutral' : 'primary'"
        :variant="step === 'cancel' || step === 'close' ? 'outline' : 'solid'"
        :icon="ICONS[step]"
        :disabled="busy"
        :label="t(`hrExpenses.custody.actions.${step}`)"
        :data-testid="`hr-custody-${step}`"
        @click="confirming = step"
      />
    </div>
    <slot v-if="confirming === 'issue' && allowed('issue')" name="issue-form" :close="() => { confirming = null }" />
    <slot v-else-if="confirming === 'return' && allowed('return')" name="return-form" :close="() => { confirming = null }" />
    <SharedInlineConfirm
      v-else-if="(confirming === 'close' || confirming === 'cancel') && allowed(confirming)"
      :color="confirming === 'cancel' ? 'error' : 'primary'"
      :title="t(`hrExpenses.custody.actions.${confirming}Title`)"
      :description="t(`hrExpenses.custody.actions.${confirming}Hint`)"
      :confirm-label="t(`hrExpenses.custody.actions.${confirming}`)"
      :pending="props.pending === confirming"
      data-testid="hr-custody-confirm"
      @confirm="confirming === 'close' ? emit('close') : emit('cancel')"
      @cancel="confirming = null"
    />
  </div>
</template>
