<script setup lang="ts">
import { BuyLinkCreateSchema, type BuyLinkIssued, type BuyLinkOption } from '@liwan/contracts'
import { useBuyLinks, useBuyLinkOptions } from '@/composables/useBuyLinks'
import { paymentLinkUrl } from '@/composables/paymentLinks'
import { saveErrorMessage } from '@/utils/formFeedback'

const emit = defineEmits<{ done: []; cancel: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const { writable, issue } = useBuyLinks()
const productSearch = ref('')
const customerSearch = ref('')
const products = useBuyLinkOptions('product', productSearch)
const customers = useBuyLinkOptions('customer', customerSearch)
const product = ref<number | null>(null)
const customer = ref<number | null>(null)
const selectedProduct = ref<BuyLinkOption | null>(null)
const selectedCustomer = ref<BuyLinkOption | null>(null)
const bound = ref(false)
const minimum = ref(1)
const maximum = ref(1)
const expires = ref('')
const busy = ref(false)
const attempted = ref(false)
const failure = ref('')
const issued = shallowRef<BuyLinkIssued | null>(null)
const address = computed(() => issued.value && typeof window !== 'undefined' ? paymentLinkUrl(window.location.origin, issued.value.path) : '')
const formId = `buy-link-${useId()}`
const locked = computed(() => !hydrated.value || busy.value || !writable.value || !!issued.value)
const body = computed(() => {
  const date = new Date(expires.value)
  return { product_id: product.value, customer_id: bound.value ? customer.value : null, min_quantity: minimum.value, max_quantity: maximum.value, expires_at: Number.isFinite(date.getTime()) ? date.toISOString() : '' }
})
const parsed = computed(() => BuyLinkCreateSchema.safeParse(body.value))
const dirty = computed(() => !issued.value && (product.value !== null || customer.value !== null || expires.value !== '' || minimum.value !== 1 || maximum.value !== 1 || bound.value))
const productItems = computed(() => selectedProduct.value && !products.data.value?.items.some(row => row.id === selectedProduct.value?.id) ? [selectedProduct.value, ...(products.data.value?.items ?? [])] : products.data.value?.items ?? [])
const customerItems = computed(() => selectedCustomer.value && !customers.data.value?.items.some(row => row.id === selectedCustomer.value?.id) ? [selectedCustomer.value, ...(customers.data.value?.items ?? [])] : customers.data.value?.items ?? [])
async function submit() {
  if (locked.value) return
  attempted.value = true
  if (!parsed.value.success || (bound.value && !customer.value) || Date.parse(body.value.expires_at) <= Date.now()) return
  busy.value = true
  failure.value = ''
  try { issued.value = await issue(parsed.value.data) }
  catch (cause) { failure.value = saveErrorMessage(cause, t('errors.generic'), t('errors.saveUncertain')) }
  finally { busy.value = false }
}
async function copy() {
  if (!issued.value || !hydrated.value) return
  try {
    await navigator.clipboard.writeText(address.value)
    toast.add({ title: t('payments.buyLinks.copied'), color: 'success' })
  } catch {
    toast.add({ title: t('payments.buyLinks.copyFailed'), color: 'warning' })
  }
}
</script>

<template>
  <SharedForbiddenState v-if="!writable" :description="t('errors.forbidden')" />
  <div v-else-if="issued" class="grid gap-(--liwan-gap-card)" data-testid="buy-link-issued">
    <UAlert color="success" variant="subtle" :title="t('payments.buyLinks.created')" :description="t('payments.buyLinks.onceHint')" />
    <UFormField :label="t('payments.buyLinks.address')">
      <UInput :model-value="address" readonly dir="ltr" class="w-full" data-testid="buy-link-address" />
    </UFormField>
    <UButton type="button" :label="t('payments.buyLinks.copy')" :disabled="!hydrated" data-testid="buy-link-copy" @click="copy" />
    <UButton type="button" color="neutral" variant="outline" :label="t('payments.buyLinks.done')" :disabled="!hydrated" @click="emit('done')" />
  </div>
  <form v-else :id="formId" class="liwan-form" novalidate @submit.prevent="submit">
    <SharedUnsavedChanges :dirty="dirty" />
    <SharedFormSection panel>
      <UFormField :label="t('payments.buyLinks.product')" name="product_id" required>
        <SharedPickList v-model="product" :items="productItems" :loading="products.isLoading.value" :error="products.error.value" :disabled="locked" test-id="buy-link-product" :search-label="t('payments.buyLinks.searchProduct')" :list-label="t('payments.buyLinks.product')" :empty-text="t('app.noResults')" @resolve="selectedProduct = $event" @update:search="productSearch = $event" @retry="products.refetch()">
          <template #row="{ item }">{{ item.name }}</template>
        </SharedPickList>
      </UFormField>
      <UFormField :label="t('payments.buyLinks.bound')" name="customer_bound" :help="t('payments.buyLinks.bindingHint')">
        <USwitch v-model="bound" :disabled="locked" :aria-label="t('payments.buyLinks.bound')" />
      </UFormField>
      <UFormField v-if="bound" :label="t('payments.buyLinks.customer')" name="customer_id" required>
        <SharedPickList v-model="customer" :items="customerItems" :loading="customers.isLoading.value" :error="customers.error.value" :disabled="locked" test-id="buy-link-customer" :search-label="t('payments.buyLinks.searchCustomer')" :list-label="t('payments.buyLinks.customer')" :empty-text="t('app.noResults')" @resolve="selectedCustomer = $event" @update:search="customerSearch = $event" @retry="customers.refetch()">
          <template #row="{ item }">{{ item.name }}</template>
        </SharedPickList>
      </UFormField>
      <div class="liwan-auto-grid liwan-field-grid">
        <UFormField :label="t('payments.buyLinks.minimum')" name="min_quantity" required><UInputNumber v-model="minimum" class="w-full" :min="1" :max="1000000" :step="1" :disabled="locked" /></UFormField>
        <UFormField :label="t('payments.buyLinks.maximum')" name="max_quantity" required><UInputNumber v-model="maximum" class="w-full" :min="minimum" :max="1000000" :step="1" :disabled="locked" /></UFormField>
      </div>
      <UFormField :label="t('payments.buyLinks.expiry')" name="expires_at" required>
        <UInput v-model="expires" type="datetime-local" dir="ltr" class="w-full" :disabled="locked" />
      </UFormField>
      <p class="text-sm text-muted">{{ t('payments.buyLinks.serverPriceHint') }}</p>
    </SharedFormSection>
    <UAlert v-if="failure || (attempted && (!parsed.success || (bound && !customer) || Date.parse(body.expires_at) <= Date.now()))" role="alert" color="error" variant="subtle" :title="failure || t('payments.buyLinks.invalid')" />
    <SharedFormActions>
      <div class="ms-auto flex flex-wrap items-center gap-2">
        <UButton type="button" color="neutral" variant="outline" :label="t('app.cancel')" :disabled="busy || !hydrated" @click="emit('cancel')" />
        <UButton type="submit" :form="formId" :label="t('payments.buyLinks.create')" :disabled="locked" :loading="busy" data-testid="buy-link-create" />
      </div>
    </SharedFormActions>
  </form>
</template>
