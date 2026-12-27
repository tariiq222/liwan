<script setup lang="ts">
import type { CardDraft } from '@/composables/statementCard'
import { CARD_SETUP_STORAGE_KEY, emptyCardDraft, gatewayTokenAnswer, gatewayTokenBody, invalidCardField, MOYASAR_TOKENS_URL } from '@/composables/statementCard'
import { errorKeyFor } from '@/composables/paymentErrors'
import type { StatementAddress } from '@/composables/paymentPay'
import { useStatementCardSetup } from '@/composables/useStatement'

// Saving a card from the statement portal. The card's values stay in this form's state, go to the gateway only, and are
// cleared once sent; the payer then passes their bank's check and returns to `/pay/cards/return`.
const props = defineProps<{ address: StatementAddress; providerId: number; merchant: string }>()
const { t } = useI18n()
const hydrated = useHydrated()
const setup = useStatementCardSetup()

const card = reactive<CardDraft>(emptyCardDraft())
const consent = ref(false)
const busy = ref(false)
const invalid = ref<keyof CardDraft | 'consent' | null>(null)
const failure = ref<string | null>(null)

const REFUSALS: Readonly<Record<string, string>> = {
  cards_unavailable: 'payments.statement.card.errors.unavailable',
  consent_required: 'payments.statement.card.errors.consent',
  rate_limited: 'payments.statement.busy.body',
}
const fieldError = (field: keyof CardDraft) => (invalid.value === field ? t(`payments.statement.card.invalid.${field}`) : undefined)

async function save() {
  if (busy.value || !hydrated.value) return
  failure.value = null
  invalid.value = invalidCardField(card) ?? (consent.value ? null : 'consent')
  if (invalid.value) return
  busy.value = true
  try {
    const begun = await setup.begin(props.address, props.providerId)
    let answer: unknown
    try {
      answer = await $fetch(MOYASAR_TOKENS_URL, { method: 'POST', body: gatewayTokenBody(begun, card), credentials: 'omit', retry: 0 })
    } catch {
      // The gateway's error carries the request that held the card: it is neither shown nor logged.
      throw new Error('The gateway refused the card')
    } finally {
      Object.assign(card, emptyCardDraft())
    }
    const { tokenId, verificationUrl } = gatewayTokenAnswer(answer)
    sessionStorage.setItem(CARD_SETUP_STORAGE_KEY, JSON.stringify({
      statementId: props.address.id, token: props.address.token, providerId: begun.provider_id, state: begun.state, tokenId,
    }))
    window.location.assign(verificationUrl)
  } catch (cause) {
    busy.value = false
    failure.value = t(errorKeyFor(cause, REFUSALS) ?? 'payments.statement.card.errors.refused')
  }
}

// Coming back from the bank's page with the browser's back button can restore this page busy: make it usable again.
useEventListener('pageshow', (event: PageTransitionEvent) => { if (event.persisted) busy.value = false })
</script>

<template>
  <form class="grid gap-(--liwan-gap-card)" novalidate @submit.prevent="save">
    <UFormField :label="t('payments.statement.card.name')" name="name" :error="fieldError('name')">
      <UInput v-model="card.name" class="w-full" autocomplete="cc-name" :disabled="!hydrated || busy" />
    </UFormField>
    <UFormField :label="t('payments.statement.card.number')" name="number" :error="fieldError('number')">
      <UInput v-model="card.number" class="w-full" dir="ltr" inputmode="numeric" autocomplete="cc-number" :disabled="!hydrated || busy" />
    </UFormField>
    <div class="grid grid-cols-3 gap-2">
      <UFormField :label="t('payments.statement.card.month')" name="month" :error="fieldError('month')">
        <UInput v-model="card.month" class="w-full" dir="ltr" inputmode="numeric" autocomplete="cc-exp-month" placeholder="MM" :maxlength="2" :disabled="!hydrated || busy" />
      </UFormField>
      <UFormField :label="t('payments.statement.card.year')" name="year" :error="fieldError('year')">
        <UInput v-model="card.year" class="w-full" dir="ltr" inputmode="numeric" autocomplete="cc-exp-year" placeholder="YY" :maxlength="4" :disabled="!hydrated || busy" />
      </UFormField>
      <UFormField :label="t('payments.statement.card.cvc')" name="cvc" :error="fieldError('cvc')">
        <UInput v-model="card.cvc" class="w-full" dir="ltr" type="password" inputmode="numeric" autocomplete="cc-csc" :maxlength="4" :disabled="!hydrated || busy" />
      </UFormField>
    </div>
    <UFormField name="consent" :error="invalid === 'consent' ? t('payments.statement.card.errors.consent') : undefined">
      <UCheckbox v-model="consent" :label="t('payments.statement.card.consent', { merchant })" :disabled="!hydrated || busy" data-testid="statement-card-consent" />
    </UFormField>
    <UAlert v-if="failure" role="alert" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="failure" data-testid="statement-card-error" />
    <UButton type="submit" size="xl" class="w-full justify-center" icon="i-lucide-lock" :loading="busy" :disabled="!hydrated" :label="t('payments.statement.card.save')" data-testid="statement-card-save" />
    <p class="text-center text-xs text-muted">{{ t('payments.statement.card.secure') }}</p>
  </form>
</template>
