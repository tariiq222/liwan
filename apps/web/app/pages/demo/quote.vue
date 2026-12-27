<script setup lang="ts">
import { errorCode } from '~/components/auth/loginFlow'
import { DEMO_EXPIRED, reportSessionEnd } from '~/utils/tenantSuspension'

// A demo visitor asks the Liwan team for a quote, with an optional message. The server knows who is asking from the
// demo session, so the form holds no identity. Vendor support reads why it asks for nothing here.
definePageMeta({ middleware: 'demo' })

const MESSAGE_MAX = 2000
// `not_found`: the server no longer knows this demo.
const REFUSAL_KEYS: Record<string, string> = {
  session_required: 'errors.api.unauthorized',
  unauthorized: 'errors.api.unauthorized',
  csrf_failed: 'demo.quote.refused',
  cross_site_request: 'demo.quote.refused',
  not_found: 'auth.demoExpired',
  validation_failed: 'demo.quote.invalid',
  rate_limited: 'errors.api.rateLimited',
}

const { t } = useI18n()
const hydrated = useHydrated()
const { vendorSupport } = useCustomerCapabilities()
const message = ref('')
const pending = ref(false)
const received = ref(false)
const errorKey = ref<string | null>(null)
const dirty = computed(() => !received.value && message.value.trim() !== '')

async function submit() {
  if (!hydrated.value || pending.value) return
  pending.value = true
  errorKey.value = null
  try {
    const { token } = await $fetch<{ token: string }>('/api/commercial/csrf')
    const text = message.value.trim()
    await $fetch('/api/commercial/demo/quote', { method: 'POST', body: text ? { message: text } : {}, headers: { 'x-liwan-csrf': token }, retry: 0 })
    received.value = true
  } catch (error) {
    const code = errorCode(error)
    if (code === DEMO_EXPIRED) {
      // The demo is over: the draft goes with it, so the leave guard does not hold the redirect.
      message.value = ''
      reportSessionEnd(DEMO_EXPIRED)
      return
    }
    errorKey.value = REFUSAL_KEYS[code ?? ''] ?? 'errors.api.unavailable'
  } finally {
    pending.value = false
  }
}
</script>

<template>
  <SharedPageContainer>
    <SharedPageHeader :title="t('demo.quote.title')" :description="vendorSupport ? undefined : t('demo.quote.description')" icon="i-lucide-receipt-text" />
    <UAlert v-if="vendorSupport" color="info" variant="subtle" icon="i-lucide-eye" role="status" :title="t('demo.quote.support.title')" :description="t('demo.quote.support.description')" />
    <UAlert v-else-if="received" role="status" color="success" variant="subtle" icon="i-lucide-mail-check" :title="t('demo.quote.received')" />
    <form v-else class="liwan-form" novalidate @submit.prevent="submit">
      <SharedUnsavedChanges :dirty="dirty" />
      <UAlert v-if="errorKey" role="alert" color="error" variant="subtle" :title="t(errorKey)" />
      <SharedFormSection panel>
        <UFormField :label="t('demo.quote.message')" name="quote-message">
          <UTextarea v-model="message" class="w-full" :rows="6" :maxlength="MESSAGE_MAX" :disabled="!hydrated || pending" />
        </UFormField>
      </SharedFormSection>
      <SharedFormActions>
        <div class="ms-auto flex flex-wrap items-center gap-2">
          <UButton type="submit" :disabled="!hydrated || pending" :loading="pending" :label="t('demo.quote.submit')" />
        </div>
      </SharedFormActions>
    </form>
  </SharedPageContainer>
</template>
