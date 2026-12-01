<script setup lang="ts">
import { ForgotPasswordInputSchema } from '@liwan/contracts'
import { useResendWait } from '@/components/auth/useResendWait'
import { accountLinkFailure, useAccountPublic } from '@/composables/useAccountPublic'
import { ApiError } from '@/composables/useApi'

// «نسيت كلمة المرور؟»: the same confirmation whether or not the email has an account, so the page reveals nothing.
definePageMeta({ layout: false, access: 'public' })

const RESEND_SECONDS = 60

const { t } = useI18n()
const { branding } = useBranding()
const { requestPasswordReset } = useAccountPublic()
const email = ref('')
const submittedEmail = ref('')
const emailTouched = ref(false)
const submitted = ref(false)
const pending = ref(false)
const sent = ref(false)
const unavailable = ref(false)
const rateLimited = ref(false)
const hydrated = useHydrated()
const resendWait = useResendWait()

useHead(() => ({ title: `${t('accountLink.forgot.title')} — ${branding.value?.name ?? t('app.productName')}` }))

const emailOk = computed(() => ForgotPasswordInputSchema.safeParse({ email: email.value }).success)
const emailError = computed(() => ((submitted.value || emailTouched.value) && !emailOk.value ? t('accountLink.forgot.emailInvalid') : undefined))

async function sendRequest(address: string) {
  pending.value = true
  unavailable.value = false
  rateLimited.value = false
  try {
    await requestPasswordReset({ email: address })
    submittedEmail.value = address.trim()
    sent.value = true
    resendWait.start(RESEND_SECONDS)
  } catch (error) {
    // The server answers 202 for every email, so a 429 or 5xx/network failure is reported honestly and keeps the email to retry.
    if (error instanceof ApiError && error.status === 429) {
      rateLimited.value = true
    } else if (accountLinkFailure(error) === 'unavailable') {
      unavailable.value = true
    } else {
      submittedEmail.value = address.trim()
      sent.value = true
      resendWait.start(RESEND_SECONDS)
    }
  } finally {
    pending.value = false
  }
}

async function submit() {
  submitted.value = true
  if (!hydrated.value || pending.value || !emailOk.value) return
  await sendRequest(email.value)
}

async function resend() {
  if (!hydrated.value || pending.value || resendWait.waiting.value || !submittedEmail.value) return
  await sendRequest(submittedEmail.value)
}

function tryAnother() {
  sent.value = false
  submittedEmail.value = ''
  email.value = ''
  emailTouched.value = false
  submitted.value = false
  unavailable.value = false
  rateLimited.value = false
  resendWait.stop()
}
</script>

<template>
  <SharedStandalonePage>
    <template #header>
      <div class="flex flex-col items-center gap-2 text-center">
        <div class="flex w-full items-center justify-between gap-2">
          <img v-if="branding?.logo_url" :src="branding.logo_url" :alt="branding.name ?? t('app.productName')" class="h-8 w-auto max-w-40 object-contain">
          <SharedBrandWordmark v-else size="md" />
          <AuthLocaleToggle />
        </div>
        <p v-if="branding?.name" class="text-sm text-muted">{{ branding.name }}</p>
        <h1 class="font-display text-2xl font-bold text-highlighted">{{ t('accountLink.forgot.title') }}</h1>
      </div>
    </template>

    <div v-if="sent" class="grid gap-4">
      <UAlert role="status" color="success" variant="subtle" icon="i-lucide-mail-check" :title="t('accountLink.forgot.sentTitle')" :description="t('accountLink.forgot.sentBody')" />
      <p v-if="submittedEmail" class="text-center text-sm text-muted" data-testid="forgot-submitted-email">
        <i18n-t keypath="accountLink.forgot.sentTo" tag="span">
          <template #email><bdi dir="ltr" class="font-medium text-highlighted">{{ submittedEmail }}</bdi></template>
        </i18n-t>
      </p>
      <p class="text-center text-xs text-muted">{{ t('accountLink.forgot.spamHint') }}</p>
      <UAlert v-if="rateLimited" role="alert" color="warning" variant="subtle" icon="i-lucide-clock" :title="t('accountLink.forgot.rateLimitedTitle')" :description="t('accountLink.forgot.rateLimitedBody')" />
      <UAlert v-else-if="unavailable" role="alert" color="warning" variant="subtle" icon="i-lucide-cloud-off" :title="t('accountLink.unavailableTitle')" :description="t('accountLink.unavailableBody')" />
      <UButton
        type="button"
        color="neutral"
        variant="outline"
        size="lg"
        class="w-full justify-center"
        :disabled="!hydrated || pending || resendWait.waiting.value"
        :loading="pending"
        :label="resendWait.waiting.value ? t('accountLink.forgot.resendIn', { seconds: resendWait.seconds.value }, resendWait.seconds.value) : t('accountLink.forgot.resend')"
        data-testid="forgot-resend"
        @click="resend"
      />
      <UButton
        type="button"
        color="neutral"
        variant="link"
        class="w-full justify-center"
        :disabled="!hydrated || pending"
        :label="t('accountLink.forgot.tryAnother')"
        data-testid="forgot-try-another"
        @click="tryAnother"
      />
      <UButton to="/login" color="neutral" variant="link" class="w-full justify-center" :label="t('accountLink.backToSignIn')" />
    </div>

    <form v-else class="liwan-form" novalidate @submit.prevent="submit">
      <p class="-mt-2 text-center text-sm text-muted">{{ t('accountLink.forgot.subtitle') }}</p>
      <UFormField :label="t('accountLink.forgot.email')" name="email" :error="emailError" required>
        <UInput
          id="email"
          v-model="email"
          type="email"
          inputmode="email"
          autocomplete="email"
          autofocus
          dir="ltr"
          class="w-full text-start"
          :disabled="!hydrated || pending"
          @blur="emailTouched = true"
        />
      </UFormField>
      <UAlert v-if="rateLimited" role="alert" color="warning" variant="subtle" icon="i-lucide-clock" :title="t('accountLink.forgot.rateLimitedTitle')" :description="t('accountLink.forgot.rateLimitedBody')" />
      <UAlert v-else-if="unavailable" role="alert" color="warning" variant="subtle" icon="i-lucide-cloud-off" :title="t('accountLink.unavailableTitle')" :description="t('accountLink.unavailableBody')" />
      <UButton type="submit" size="lg" class="w-full justify-center" :disabled="!hydrated || pending" :loading="pending" :label="unavailable ? t('accountLink.retry') : t('accountLink.forgot.submit')" />
      <UButton to="/login" color="neutral" variant="link" class="justify-center" :label="t('accountLink.backToSignIn')" />
    </form>
  </SharedStandalonePage>
</template>
