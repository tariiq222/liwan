<script setup lang="ts">
import { payPath } from '@/utils/cardPayment'
import { aiTopupAction, aiTopupRefusalKey, formatSubscriptionMoney, refusalCode } from '@/utils/subscription'
import { useCustomerCapabilities, useSubscriptionApi } from '@/composables/useSubscription'
const { t, locale } = useI18n(); const api = useSubscriptionApi(); const { can, rootCompany } = useCustomerCapabilities(); const hydrated = useHydrated()
// Buying a balance places an order, so it is the root company's subscription manager's alone (owner decision 2026-11-29); the control plane repeats the check.
const allowed = computed(() => can('subscription.manage'))
// A branch session or a plain reader sees why instead of a generic refusal.
const rootRequired = computed(() => !allowed.value && can('subscription.read') && !rootCompany.value)
const { data, error, pending, refresh } = await useAsyncData('subscription:ai-balance', async () => ({ subscription: await api.subscription(), catalog: await api.aiTopupCatalog() }), { immediate: allowed.value })
definePageMeta({ middleware: 'customer-commercial' })

const chosen = ref<number | null>(null); const confirming = ref(false); const busy = ref(false); const failure = ref<unknown>(null)
const chosenValue = computed({ get: () => (chosen.value === null ? undefined : String(chosen.value)), set: (value: string | undefined) => { chosen.value = value ? Number(value) : null; confirming.value = false; failure.value = null } })
const money = (minor: number) => formatSubscriptionMoney({ minor, currency: data.value?.catalog.currency ?? 'SAR', exponent: data.value?.catalog.exponent ?? 2 }, locale.value)
const options = computed(() => (data.value?.catalog.amounts_minor ?? []).map(minor => ({ value: String(minor), label: money(minor) })))
const failureMessage = computed(() => t(refusalCode(failure.value) === 'root_company_required' ? 'subscription.change.rootCompanyRequired' : aiTopupRefusalKey(refusalCode(failure.value))))
// The amount is shown and confirmed first; only the confirmation places the order and its invoice, and the customer then pays it.
async function order() {
  if (!hydrated.value || !allowed.value || busy.value || chosen.value === null || !data.value) return
  busy.value = true; failure.value = null
  // The key follows the amount on the subscription revision this page loaded: sent again after a lost answer it replays the first order,
  // and the same amount bought from a later page (every order moves the revision) is a new purchase.
  const action = aiTopupAction(chosen.value, data.value.subscription.revision)
  try {
    const { revision } = await api.subscription()
    const { order } = await api.orderAiTopup(action, { amount_minor: chosen.value, expected_subscription_revision: revision })
    api.done(action)
    await navigateTo(payPath(order.id))
  } catch (cause) {
    failure.value = cause
    // The same key met a different decision: the next try starts a new purchase.
    if (refusalCode(cause) === 'idempotency_conflict') api.done(action)
  } finally { busy.value = false }
}
</script>
<template>
  <SharedSettingsPage>
    <SharedPageHeader :title="t('subscription.topup.pageTitle')" back-to="/subscription" :back-label="t('settings.sections.billing.subscription')" />
    <SharedForbiddenState v-if="!allowed && !rootRequired" :description="t('subscription.request.askManager')" />
    <div v-else-if="rootRequired" class="space-y-3" data-testid="ai-balance-root-company-required">
      <UAlert color="warning" variant="subtle" role="status" :title="t('subscription.change.rootCompanyRequired')" />
      <UButton to="/subscription" color="neutral" variant="outline">{{ t('subscription.status.viewSubscription') }}</UButton>
    </div>
    <SharedPageState v-else :loading="pending && !data" :error="error" @retry="refresh">
      <SharedRecordSection v-if="data" variant="panel" :title="t('subscription.topup.title')" :description="t('subscription.topup.intro')">
        <p v-if="!options.length" class="text-sm text-muted" data-testid="ai-balance-none">{{ t('subscription.topup.none') }}</p>
        <div v-else class="space-y-4">
          <SharedOptionCards v-model="chosenValue" :options="options" :label="t('subscription.topup.amounts')" :disabled="busy" />
          <SharedInlineConfirm
            v-if="confirming && chosen !== null" color="primary" :title="t('subscription.topup.confirmTitle')" :description="t('subscription.topup.confirmDescription', { amount: money(chosen) })"
            :confirm-label="t('subscription.topup.confirm')" :pending="busy" :disabled="busy" @confirm="order" @cancel="confirming = false; failure = null"
          />
          <UAlert v-if="failure" color="error" variant="subtle" role="alert" data-testid="ai-balance-refusal" :title="failureMessage" />
          <SharedFormActions v-if="!confirming">
            <UButton type="button" color="neutral" variant="outline" to="/subscription" :label="t('app.cancel')" />
            <UButton type="button" :disabled="!hydrated || chosen === null" :label="t('subscription.topup.continue')" data-testid="ai-balance-continue" @click="confirming = true" />
          </SharedFormActions>
        </div>
      </SharedRecordSection>
    </SharedPageState>
  </SharedSettingsPage>
</template>
