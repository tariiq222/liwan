<script setup lang="ts">
import { errorCode } from '~/components/auth/loginFlow'
import { DEMO_EXPIRED, reportSessionEnd } from '~/utils/tenantSuspension'

// A demo visitor asks the Liwan team to call using their registered contact details. The request carries no demo data.
// Vendor support reads why it cannot request a call here.
definePageMeta({ middleware: 'demo' })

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
const pending = ref(false)
const received = ref(false)
const errorKey = ref<string | null>(null)

async function submit() {
  if (!hydrated.value || pending.value || received.value || vendorSupport.value) return
  pending.value = true
  errorKey.value = null
  try {
    const { token } = await $fetch<{ token: string }>('/api/commercial/csrf')
    await $fetch('/api/commercial/demo/quote', { method: 'POST', body: {}, headers: { 'x-liwan-csrf': token }, retry: 0 })
    received.value = true
  } catch (error) {
    const code = errorCode(error)
    if (code === DEMO_EXPIRED) {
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
    <SharedPageHeader :title="t('demo.quote.title')" :description="vendorSupport ? undefined : t('demo.quote.description')" icon="i-lucide-phone" />
    <UAlert v-if="vendorSupport" color="info" variant="subtle" icon="i-lucide-eye" role="status" :title="t('demo.quote.support.title')" :description="t('demo.quote.support.description')" />
    <UAlert v-else-if="received" role="status" color="success" variant="subtle" icon="i-lucide-mail-check" :title="t('demo.quote.received')" />
    <div v-else class="liwan-form">
      <UAlert v-if="errorKey" role="alert" color="error" variant="subtle" :title="t(errorKey)" />
      <SharedFormActions>
        <div class="ms-auto flex flex-wrap items-center gap-2">
          <UButton type="button" icon="i-lucide-phone" :disabled="!hydrated || pending" :loading="pending" :label="t('demo.quote.submit')" @click="submit" />
        </div>
      </SharedFormActions>
    </div>
  </SharedPageContainer>
</template>
