<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import type { FinanceCurrencyRate } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { financeToday } from '@/composables/finance/financeFiscalSetup'
import { useCreateCurrencyRate, useUpdateCurrencyRate } from '@/composables/finance/useFinanceCurrency'
import { currencyErrorMessage, formatRate, parseRate, rateCreateBody, rateIsDirty, rateIssues, type RateDraft } from './currencyModel'

// One rate of a currency: how many company units one foreign unit is worth on a day. Creating takes the day and the rate;
// editing changes the rate only and sends the rate it was read with, so a change made meanwhile is refused (409) and the
// saved rate is shown again instead of being overwritten.
const props = defineProps<{ code: string; companyCurrency: string; backTo: RouteLocationRaw; rate?: FinanceCurrencyRate }>()
const emit = defineEmits<{ saved: []; conflict: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const create = useCreateCurrencyRate()
const updateRate = useUpdateCurrencyRate()
const editing = computed(() => !!props.rate)
const draft = reactive<RateDraft>({ date: props.rate?.date ?? financeToday(), rate: props.rate ? String(props.rate.rate) : '' })
const initial = { ...draft }
const attempted = ref(false)
const saved = ref(false)
const refused = ref<unknown>(null)
const pending = computed(() => create.isPending.value || updateRate.isPending.value)
const issues = computed(() => rateIssues(draft, editing.value))
const dirty = computed(() => rateIsDirty(draft, initial, saved.value))
const preview = computed(() => {
  const rate = parseRate(draft.rate)
  return rate === null ? '' : t('financeCurrency.rates.equation', { code: props.code, rate: formatRate(rate), company: props.companyCurrency })
})

function fieldError(field: keyof RateDraft): string | undefined {
  if (refused.value instanceof ApiError && refused.value.field === field) return currencyErrorMessage(refused.value, t)
  const issue = attempted.value ? issues.value[field] : undefined
  return issue ? t(`financeCurrency.rates.form.${issue}`) : undefined
}
const formError = computed(() => {
  const cause = refused.value
  if (!cause || (cause instanceof ApiError && (cause.field === 'date' || cause.field === 'rate'))) return ''
  return currencyErrorMessage(cause, t)
})

async function submit() {
  if (!hydrated.value || pending.value) return
  attempted.value = true
  refused.value = null
  if (Object.keys(issues.value).length) return
  try {
    if (props.rate) {
      await updateRate.mutateAsync({ id: props.rate.id, body: { rate: parseRate(draft.rate)!, expected_rate: props.rate.rate } })
    } else {
      await create.mutateAsync({ code: props.code, body: rateCreateBody(draft)! })
    }
    saved.value = true
    await nextTick()
    emit('saved')
  } catch (cause) {
    refused.value = cause
    if (cause instanceof ApiError && cause.status === 409 && cause.code === 'conflict') emit('conflict')
  }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <UForm novalidate :state="draft" class="liwan-form" method="post" data-testid="finance-rate-form" @submit="submit">
    <UAlert v-if="formError" role="alert" color="error" variant="subtle" :title="formError" data-testid="finance-rate-form-error" />
    <SharedFormSection panel :title="t('financeCurrency.rates.form.details')" :description="t('financeCurrency.rates.form.hint', { code, company: companyCurrency })">
      <div class="liwan-auto-grid gap-4">
        <UFormField :label="t('financeCurrency.rates.columns.date')" name="finance-rate-date" :required="!editing" :help="editing ? t('financeCurrency.rates.form.dateFixed') : undefined" :error="fieldError('date')">
          <UInput v-if="editing" id="finance-rate-date" class="w-full" dir="ltr" disabled :model-value="draft.date ?? ''" />
          <SharedDateField v-else id="finance-rate-date" v-model="draft.date" :disabled="!hydrated || pending" />
        </UFormField>
        <UFormField :label="t('financeCurrency.rates.form.rate', { company: companyCurrency })" name="finance-rate-rate" required :help="preview || undefined" :error="fieldError('rate')">
          <UInput id="finance-rate-rate" v-model="draft.rate" class="w-full tabular-nums" dir="ltr" inputmode="decimal" :disabled="!hydrated || pending" data-testid="finance-rate-input" />
        </UFormField>
      </div>
      <p v-if="rate" class="mt-3 text-sm text-muted">{{ t('financeCurrency.rates.form.saved') }} <bdi dir="ltr" class="tabular-nums">{{ formatRate(rate.rate) }}</bdi></p>
    </SharedFormSection>
    <SharedFormActions>
      <span class="text-xs text-muted">{{ t('financeCurrency.rates.form.requiredHint') }}</span>
      <div class="ms-auto flex flex-wrap items-center gap-2">
        <UButton type="button" color="neutral" variant="outline" :to="backTo" :label="t('app.cancel')" />
        <UButton type="submit" color="primary" :icon="editing ? undefined : 'i-lucide-plus'" :disabled="!hydrated || pending" :loading="pending" :label="t(editing ? 'financeCurrency.rates.form.update' : 'financeCurrency.rates.form.create')" data-testid="finance-rate-submit" />
      </div>
    </SharedFormActions>
  </UForm>
</template>
