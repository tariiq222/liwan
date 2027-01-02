<script setup lang="ts">
import { useBuyLinks } from '@/composables/useBuyLinks'
import { formatPayDateTime } from '@/composables/paymentPay'

const { t, locale } = useI18n()
const hydrated = useHydrated()
const page = ref(1)
const { query, writable, revoke } = useBuyLinks(() => (page.value - 1) * 20)
const items = computed(() => query.data.value?.items ?? [])
const pages = computed(() => Math.ceil((query.data.value?.total ?? 0) / 20))
const withdrawing = ref<number | null>(null)
const failure = ref(false)
async function withdraw() {
  if (!withdrawing.value || !writable.value) return
  failure.value = false
  try { await revoke.mutateAsync(withdrawing.value); withdrawing.value = null }
  catch { failure.value = true }
}
</script>

<template>
  <SharedRecordSection id="buy-links" class="liwan-settings-anchor" :title="t('payments.buyLinks.title')" :description="t('payments.buyLinks.hint')" data-testid="buy-links-settings">
    <template #actions>
      <UButton v-if="writable" to="/settings/apps/payments/buy-links/new" icon="i-lucide-plus" :label="t('payments.buyLinks.create')" data-testid="buy-link-new" />
    </template>
    <SharedForbiddenState v-if="!writable" :description="t('errors.forbidden')" />
    <SharedPageState v-else :loading="query.isLoading.value" :error="query.error.value" :empty="!items.length" :empty-text="t('payments.buyLinks.empty')" @retry="query.refetch()">
      <ul class="grid gap-2">
        <SharedSubCard v-for="link in items" :key="link.id" as="li" class="grid gap-2">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <p class="text-sm font-semibold text-highlighted">{{ link.product.name }}</p>
            <SharedStatusBadge :tone="link.state === 'active' ? 'success' : 'neutral'" :label="t(`payments.buyLinks.states.${link.state}`)" />
          </div>
          <p class="text-sm text-muted">{{ link.customer?.name ?? t('payments.buyLinks.public') }}</p>
          <p class="text-xs text-muted">{{ t('payments.buy.quantityHint', { min: link.min_quantity, max: link.max_quantity }) }}</p>
          <p class="text-xs text-muted">{{ t('payments.buy.expires', { date: formatPayDateTime(link.expires_at, locale) }) }}</p>
          <UButton v-if="link.state === 'active'" type="button" color="neutral" variant="outline" :label="t('payments.buyLinks.revoke')" :disabled="!hydrated || revoke.isPending.value" @click="withdrawing = link.id" />
        </SharedSubCard>
      </ul>
      <SharedListFooter v-if="pages > 1" v-model:page="page" :pages="pages" :disabled="query.isFetching.value" :count-label="t('payments.buyLinks.count', { count: query.data.value?.total ?? 0 })" />
    </SharedPageState>
    <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="t('errors.generic')" />
    <SharedInlineConfirm v-if="withdrawing !== null" :title="t('payments.buyLinks.revoke')" :description="t('payments.buyLinks.revokeHint')" :confirm-label="t('payments.buyLinks.revoke')" :pending="revoke.isPending.value" @confirm="withdraw" @cancel="withdrawing = null" />
  </SharedRecordSection>
</template>
