<script setup lang="ts">
import { BuyLinkChallengeRequestSchema } from '@liwan/contracts'
import { normalizeBuyCode, useBuyLink } from '@/composables/useBuyLink'
import { formatPayAmount, formatPayDateTime, isInvalidLink } from '@/composables/paymentPay'

const props = defineProps<{ token: unknown }>()
const { t, locale } = useI18n()
const hydrated = useHydrated()
const { preview, quote, quantity, verified, challengeId, resendAt, busy, loading, error, priceChanged, validQuantity, load, challenge, verify, requestQuote, confirm: confirmPurchase, cancel, resetBuyer } = useBuyLink(() => props.token)
const email = ref('')
const code = ref('')
const normalizedCode = computed(() => normalizeBuyCode(code.value))
const now = ref(Date.now())
let timer: ReturnType<typeof setInterval> | undefined
onMounted(() => { void load(); timer = setInterval(() => { now.value = Date.now() }, 1000) })
onBeforeUnmount(() => { if (timer) clearInterval(timer) })
const locked = computed(() => !hydrated.value || busy.value)
const emailValid = computed(() => BuyLinkChallengeRequestSchema.safeParse({ access_token: props.token, email: email.value.trim() }).success)
const resendSeconds = computed(() => Math.max(0, Math.ceil((resendAt.value - now.value) / 1000)))
const invalid = computed(() => !preview.value && (!error.value || isInvalidLink(error.value)))
// A live link that sells nothing now: the server never tells the buyer why, and no detail of theirs would change it.
const unavailable = computed(() => !preview.value && (error.value as { status?: number } | null)?.status === 422)
function changeBuyer() { resetBuyer(); email.value = ''; code.value = '' }
async function proceed() {
  const path = await confirmPurchase()
  if (path) await navigateTo(path)
}
function cancelReview() { cancel(); email.value = ''; code.value = ''; void load() }
</script>

<template>
  <SharedLoadingSkeleton v-if="loading || (!preview && !error && !hydrated)" />
  <UAlert v-else-if="invalid || isInvalidLink(error)" role="alert" color="error" variant="subtle" icon="i-lucide-link-2-off" :title="t('payments.pay.states.invalidLink.title')" :description="t('payments.pay.states.invalidLink.body')" data-testid="buy-invalid" />
  <UAlert v-else-if="unavailable" role="alert" color="warning" variant="subtle" icon="i-lucide-link-2-off" :title="t('payments.buy.unavailable')" :description="t('payments.buy.unavailableHint')" data-testid="buy-unavailable" />
  <div v-else class="grid gap-(--liwan-gap-card)">
    <UAlert v-if="error" role="alert" color="warning" variant="subtle" :title="t('payments.buy.failed')" :description="t('payments.buy.retryHint')" data-testid="buy-error" />
    <UButton v-if="!preview" type="button" :label="t('payments.pay.retry')" :disabled="locked" @click="load" />
    <template v-else>
      <SharedFormSection :title="preview.product_name">
        <p class="text-sm text-muted">{{ t(preview.customer_bound ? 'payments.buy.boundHint' : 'payments.buy.publicHint') }}</p>
        <p class="text-sm text-muted">{{ t('payments.buy.expires', { date: formatPayDateTime(preview.expires_at, locale) }) }}</p>
      </SharedFormSection>
      <form v-if="!verified && !challengeId" class="grid gap-(--liwan-gap-card)" @submit.prevent="challenge(email)">
        <UFormField :label="t('payments.buy.email')" name="email" required>
          <UInput id="buy-email" v-model="email" type="email" autocomplete="email" dir="ltr" class="w-full" :disabled="locked" :maxlength="254" required data-testid="buy-email" />
        </UFormField>
        <UButton type="submit" size="lg" class="justify-center" :label="t('payments.buy.sendCode')" :disabled="locked || !emailValid" :loading="busy" data-testid="buy-challenge" />
      </form>
      <form v-else-if="!verified" class="grid gap-(--liwan-gap-card)" @submit.prevent="verify(normalizedCode)">
        <UAlert color="neutral" variant="subtle" :title="t('payments.buy.codeSent')" :description="t('payments.buy.codeSentHint')" />
        <UFormField :label="t('payments.buy.code')" name="code" required>
          <UInput id="buy-code" v-model="code" inputmode="numeric" autocomplete="one-time-code" dir="ltr" class="w-full" :maxlength="32" :disabled="locked" required data-testid="buy-code" />
        </UFormField>
        <UButton type="submit" size="lg" class="justify-center" :label="t('payments.buy.verify')" :disabled="locked || !/^\d{6}$/.test(normalizedCode)" :loading="busy" data-testid="buy-verify" />
        <UButton type="button" color="neutral" variant="outline" :label="resendSeconds ? t('payments.buy.resendWait', { seconds: resendSeconds }) : t('payments.buy.resend')" :disabled="locked || resendSeconds > 0" @click="challenge(email)" />
        <UButton type="button" color="neutral" variant="ghost" :label="t('payments.buy.changeEmail')" :disabled="locked" @click="changeBuyer" />
      </form>
      <template v-else>
        <form class="grid gap-(--liwan-gap-card)" @submit.prevent="requestQuote">
          <UFormField :label="t('payments.buy.quantity')" name="quantity" :help="t('payments.buy.quantityHint', { min: preview.min_quantity, max: preview.max_quantity })">
            <UInputNumber id="buy-quantity" v-model="quantity" class="w-full" :min="preview.min_quantity" :max="preview.max_quantity" :step="1" :disabled="locked" data-testid="buy-quantity" />
          </UFormField>
          <UButton v-if="!quote" type="submit" size="lg" class="justify-center" :label="t('payments.buy.review')" :disabled="locked || !validQuantity" :loading="busy" data-testid="buy-quote" />
        </form>
        <UAlert v-if="priceChanged" role="alert" color="warning" variant="subtle" :title="t('payments.buy.priceChanged')" :description="t('payments.buy.priceChangedHint')" data-testid="buy-price-changed" />
        <SharedFormSection v-if="quote" :title="t('payments.buy.reviewTitle')">
          <p class="text-sm">{{ t('payments.buy.reviewQuantity', { quantity: quote.quantity }) }}</p>
          <bdi dir="ltr" class="font-display text-xl font-bold tabular-nums">{{ formatPayAmount(quote.total, quote.currency) }} {{ quote.currency }}</bdi>
          <p class="text-sm text-muted">{{ t('payments.buy.freezeHint') }}</p>
          <UButton type="button" size="lg" class="w-full justify-center" :label="t('payments.buy.confirm')" :disabled="locked" :loading="busy" data-testid="buy-confirm" @click="proceed" />
        </SharedFormSection>
        <UButton type="button" color="neutral" variant="ghost" :label="t('app.cancel')" :disabled="locked" data-testid="buy-cancel" @click="cancelReview" />
      </template>
    </template>
  </div>
</template>
