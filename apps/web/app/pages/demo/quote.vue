<script setup lang="ts">
import { normalizeMobileInput } from '@/composables/useMe'
import { errorCode } from '~/components/auth/loginFlow'
import { DEMO_EXPIRED, reportSessionEnd } from '~/utils/tenantSuspension'

// Explicit sales interest carries only the form fields; registration identity stays on the server.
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
const received = ref<'received' | 'already_received' | null>(null)
const errorKey = ref<string | null>(null)
const company = ref('')
const activity = ref('')
const contact = ref<'registered' | 'alternate'>('registered')
const contactName = ref('')
const contactMobile = ref('')
const contactChoices = computed(() => [
  { value: 'registered', label: t('demo.quote.registered'), description: t('demo.quote.registeredHint') },
  { value: 'alternate', label: t('demo.quote.alternate'), description: t('demo.quote.alternateHint') },
])
const singleLine = (value: string) => value.trim().length >= 1 && value.trim().length <= 120 && !/[\r\n\u2028\u2029]/.test(value)
watch(contact, () => { contactName.value = ''; contactMobile.value = '' })

async function submit() {
  if (!hydrated.value || pending.value || received.value || vendorSupport.value) return
  const normalizedMobile = normalizeMobileInput(contactMobile.value)
  if (!singleLine(company.value) || !singleLine(activity.value)
    || (contact.value === 'alternate' && (!singleLine(contactName.value) || !/^\+[1-9]\d{7,14}$/.test(normalizedMobile)))) {
    errorKey.value = 'demo.quote.invalid'
    return
  }
  const body = contact.value === 'registered'
    ? { company: company.value.trim(), activity: activity.value.trim(), contact: 'registered' as const }
    : { company: company.value.trim(), activity: activity.value.trim(), contact: 'alternate' as const, contact_name: contactName.value.trim(), contact_mobile: normalizedMobile }
  pending.value = true
  errorKey.value = null
  try {
    const { token } = await $fetch<{ token: string }>('/api/commercial/csrf')
    const answer = await $fetch<{ status: 'received' | 'already_received' }>('/api/commercial/demo/quote', { method: 'POST', body, headers: { 'x-liwan-csrf': token }, retry: 0 })
    received.value = answer.status
    company.value = ''
    activity.value = ''
    contactName.value = ''
    contactMobile.value = ''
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
    <SharedPageHeader :title="t('demo.quote.title')" :description="vendorSupport ? undefined : t('demo.quote.description')" icon="i-lucide-handshake" />
    <UAlert v-if="vendorSupport" color="info" variant="subtle" icon="i-lucide-eye" role="status" :title="t('demo.quote.support.title')" :description="t('demo.quote.support.description')" />
    <UAlert v-else-if="received" role="status" color="success" variant="subtle" icon="i-lucide-mail-check" :title="t(received === 'already_received' ? 'demo.quote.alreadyReceived' : 'demo.quote.received')" :description="t(received === 'already_received' ? 'demo.quote.alreadyReceivedHint' : 'demo.quote.receivedHint')" />
    <form v-else class="liwan-form" novalidate @submit.prevent="submit">
      <SharedFormSection :title="t('demo.quote.companySection')" :description="t('demo.quote.companyHint')" panel>
        <div class="grid grid-cols-1 gap-(--liwan-gap-card) md:grid-cols-2">
          <UFormField :label="t('demo.quote.company')" name="company" required>
            <UInput v-model="company" name="company" autocomplete="organization" :maxlength="120" :disabled="!hydrated || pending" class="w-full" data-testid="quote-company" />
          </UFormField>
          <UFormField :label="t('demo.quote.activity')" :help="t('demo.quote.activityHint')" name="activity" required>
            <UInput v-model="activity" name="activity" :maxlength="120" :disabled="!hydrated || pending" class="w-full" data-testid="quote-activity" />
          </UFormField>
        </div>
      </SharedFormSection>
      <SharedFormSection :title="t('demo.quote.contactSection')" panel>
        <div class="flex flex-col gap-(--liwan-gap-card)">
          <URadioGroup v-model="contact" :items="contactChoices" :legend="t('demo.quote.contactChoice')" variant="card" :ui="{ fieldset: 'grid grid-cols-1 gap-(--liwan-gap-card) md:grid-cols-2', item: 'h-full', description: 'text-toned' }" :disabled="!hydrated || pending" class="w-full" data-testid="quote-contact" />
          <div v-if="contact === 'alternate'" class="grid grid-cols-1 gap-(--liwan-gap-card) md:grid-cols-2">
            <UFormField :label="t('demo.quote.contactName')" name="contact_name" required>
              <UInput v-model="contactName" name="contact_name" autocomplete="name" :maxlength="120" :disabled="!hydrated || pending" class="w-full" data-testid="quote-contact-name" />
            </UFormField>
            <UFormField :label="t('demo.quote.contactMobile')" :help="t('demo.quote.mobileHint')" name="contact_mobile" required>
              <UInput v-model="contactMobile" name="contact_mobile" type="tel" autocomplete="tel" dir="ltr" :maxlength="40" :disabled="!hydrated || pending" class="w-full" data-testid="quote-contact-mobile" />
            </UFormField>
          </div>
        </div>
      </SharedFormSection>
      <p class="flex items-start gap-2 text-sm leading-relaxed text-muted"><UIcon name="i-lucide-shield-check" class="mt-0.5 size-4 shrink-0" aria-hidden="true" />{{ t('demo.quote.sharing') }}</p>
      <UAlert v-if="errorKey" role="alert" color="error" variant="subtle" :title="t(errorKey)" />
      <SharedFormActions>
        <div class="ms-auto flex w-full flex-wrap items-center gap-2 sm:w-auto">
          <UButton type="submit" size="lg" class="w-full justify-center sm:w-auto" icon="i-lucide-send" :disabled="!hydrated || pending" :loading="pending" :label="t('demo.quote.submit')" />
        </div>
      </SharedFormActions>
    </form>
  </SharedPageContainer>
</template>
