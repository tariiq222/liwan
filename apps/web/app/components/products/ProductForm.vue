<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import { PRODUCT_LIMITS, type Product, type ProductInvoicePolicy, type ProductType } from '@liwan/contracts'
import { saveErrorMessage } from '@/utils/formFeedback'
import { productInventoryRefusalKey, productManagedReason, productPolicyRefusalKey, productFormField, productAlertVisible, type ProductFormField } from '@/composables/products/productErrors'
import { useProductInventoryOffered } from '@/composables/products/productInventory'
import { INVOICE_POLICIES, invoicePolicyOffered } from '@/composables/products/productInvoicePolicy'
import { useNewProductManagedElsewhere, useProductManagedElsewhere } from '@/composables/products/productManagement'
import { productCreateBody, productPatchBody, type ProductAbilities, type ProductDraft } from '@/composables/products/productPayload'
import type { ImageChange } from '@/composables/imageUpload'
import { useCreateProduct, useUpdateProduct } from '@/composables/products/useProducts'
import { useProductTaxChoices } from '@/composables/products/useProductTaxChoices'
import ImageUploadField from '@/components/shared/form/ImageUploadField.vue'
import ProductTaxField from './ProductTaxField.vue'

// The create and edit form of a product. What a user may change follows two separate rights: the definition
// (`products.manage`) and the price (`products.prices.manage`). A holder of the price right alone changes the price and
// nothing else; a holder of the definition right alone sees the price read-only. A product another company manages is
// read-only with the reason, instead of failing on save.
const props = defineProps<{ product?: Product | null; backTo: RouteLocationRaw }>()
const emit = defineEmits<{ saved: [product: Product] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()
const abilities = computed<ProductAbilities>(() => ({ manage: can('products.manage'), prices: can('products.prices.manage') }))
// A new product is refused before the user types when this session could not save it (a shared product in a branch).
const ownerElsewhere = useProductManagedElsewhere(() => props.product)
const newElsewhere = useNewProductManagedElsewhere(() => !props.product)
const managedElsewhere = computed(() => props.product ? ownerElsewhere.value : newElsewhere.value)

const name = ref('')
const type = ref<ProductType>('service')
const description = ref('')
const code = ref('')
const price = ref<number | null>(null)
const priceInput = ref('')
const priceError = ref<string>()
const taxId = ref<number | null>(null)
const image = ref<ImageChange>({ kind: 'keep' })
const trackInventory = ref(false)
// The switch exists for goods while the tenant has inventory; a service is never tracked.
const inventoryOffered = useProductInventoryOffered(() => props.product)
// The invoicing policy of goods exists on a saved product while the tenant delivers by picking (the key is on the product).
const invoicePolicy = ref<ProductInvoicePolicy>('ordered')
const policyOffered = computed(() => invoicePolicyOffered(props.product, type.value))
const nameError = ref<string>()
watch(name, () => { nameError.value = undefined })

function parsePrice(raw: string): number | null {
  const trimmed = raw.trim()
  if (!trimmed) return null
  const value = Number(trimmed)
  return Number.isFinite(value) && value >= 0 && value <= PRODUCT_LIMITS.price ? value : null
}

function onPriceInput(raw: string) {
  priceInput.value = raw
  priceError.value = undefined
  const trimmed = raw.trim()
  if (!trimmed) { price.value = null; return }
  const parsed = parsePrice(trimmed)
  if (parsed === null) {
    priceError.value = t('products.form.errors.list_price')
    return
  }
  price.value = parsed
}

const priceUnit = computed(() => props.product?.price.currency.symbol || props.product?.price.currency.name)
const priceUnitLabel = computed(() => props.product?.price.currency.name)

// A new product offers a tax only when the establishment has taxes to choose from; an existing one when it carries the key.
const taxChoices = useProductTaxChoices(() => abilities.value.manage && !managedElsewhere.value && (!props.product || props.product.taxes !== undefined))
const choices = computed(() => taxChoices.data.value?.items ?? [])
const taxOffered = computed(() => props.product ? props.product.taxes !== undefined : choices.value.length > 0)
const priceOffered = computed(() => !!props.product || abilities.value.prices)

const savedState = ref('')
const attempted = ref(false)
const snapshot = () => JSON.stringify([name.value, code.value, type.value, description.value, price.value, priceInput.value, taxId.value, image.value.kind === 'set' ? image.value.image.data.length : image.value.kind, trackInventory.value, invoicePolicy.value])
const dirty = computed(() => savedState.value !== snapshot())
// A refetch hands the form the same product again: it must not wipe what the user typed, so the draft is replaced only
// for another product or while nothing was typed.
let initialised = false
watch(() => props.product, (product, previous) => {
  if (initialised && previous?.id === product?.id && dirty.value) return
  initialised = true
  attempted.value = false
  name.value = product?.name ?? ''
  type.value = product?.type ?? 'service'
  description.value = product?.description ?? ''
  code.value = product?.code ?? ''
  price.value = product?.list_price ?? null
  priceInput.value = product?.list_price !== undefined && product?.list_price !== null ? String(product.list_price) : ''
  priceError.value = undefined
  taxId.value = null
  image.value = { kind: 'keep' }
  trackInventory.value = product?.track_inventory ?? false
  invoicePolicy.value = product?.invoice_policy ?? 'ordered'
  savedState.value = snapshot()
}, { immediate: true })

const formError = ref<unknown>(null)
const managedReason = computed(() => productManagedReason(formError.value))
const inventoryRefusal = computed(() => productInventoryRefusalKey(formError.value) ?? productPolicyRefusalKey(formError.value))
const errorMessage = computed(() => managedReason.value
  ? t(`products.managed.${managedReason.value}`)
  : inventoryRefusal.value ? t(inventoryRefusal.value)
  : formError.value ? saveErrorMessage(formError.value, t('errors.generic'), t('errors.saveUncertain')) : undefined)
const refused = computed(() => productFormField(formError.value))
const fieldErrors = computed<Record<ProductFormField, string>>(() => ({
  name: t('products.form.errors.name'),
  code: t('products.form.errors.code'),
  type: t('products.form.errors.type'),
  list_price: t('products.form.errors.list_price'),
  description: t('products.form.errors.description'),
  image: t('products.form.errors.image'),
  taxes: t('products.form.errors.taxes'),
  invoice_policy: t('products.form.errors.invoice_policy'),
}))
const errorAt = (field: ProductFormField) => refused.value === field ? fieldErrors.value[field] : undefined
const renderedFields = computed(() => {
  const shown = new Set<ProductFormField>(['name', 'code', 'type', 'description', 'image'])
  if (priceOffered.value) shown.add('list_price')
  if (taxOffered.value) shown.add('taxes')
  if (policyOffered.value) shown.add('invoice_policy')
  return shown
})
const alertVisible = computed(() => productAlertVisible(formError.value, renderedFields.value))

const { mutateAsync: create, isPending: creating } = useCreateProduct()
const { mutateAsync: update, isPending: updating } = useUpdateProduct()
const pending = computed(() => creating.value || updating.value)
const locked = computed(() => !hydrated.value || pending.value || !!managedElsewhere.value)
const definitionOff = computed(() => locked.value || !abilities.value.manage)
const priceOff = computed(() => locked.value || !abilities.value.prices)
const submitOff = computed(() => definitionOff.value && priceOff.value)

const draftOf = (): ProductDraft => ({
  name: name.value, code: code.value, type: type.value, description: description.value, price: price.value, taxId: taxId.value, image: image.value,
  trackInventory: inventoryOffered.value ? type.value === 'goods' && trackInventory.value : null,
  invoicePolicy: policyOffered.value ? invoicePolicy.value : null,
})
// An edit that changes nothing saves nothing and returns the product as it is.
async function edit(product: Product) {
  const patch = productPatchBody(product, draftOf(), abilities.value)
  return Object.keys(patch).length ? update({ id: product.id, patch }) : product
}

let submitting = false
async function submit() {
  if (submitOff.value || submitting) return
  attempted.value = true
  if (abilities.value.manage && !name.value.trim()) {
    nameError.value = t('products.form.nameRequired')
    await nextTick()
    if (typeof document !== 'undefined') document.getElementById('product-name')?.focus()
    return
  }
  if (abilities.value.prices && priceOffered.value && (priceInput.value.trim() || props.product?.list_price != null) && parsePrice(priceInput.value) === null) {
    priceError.value = t('products.form.errors.list_price')
    await nextTick()
    if (typeof document !== 'undefined') document.querySelector<HTMLElement>('[data-field="product-price"] input')?.focus()
    return
  }
  submitting = true
  formError.value = null
  try {
    const saved = props.product ? await edit(props.product) : await create(productCreateBody(draftOf(), abilities.value))
    savedState.value = snapshot()
    emit('saved', saved)
  } catch (error) {
    formError.value = error
  } finally { submitting = false }
}

const policyItems = computed(() => INVOICE_POLICIES.map(value => ({ value, label: t(`products.form.invoicePolicies.${value}`) })))
const typeItems = computed(() => [
  { value: 'service', label: t('products.type.service') },
  { value: 'goods', label: t('products.type.goods') },
])
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <UForm :state="{ name, price }" class="liwan-form" method="post" :loading-auto="false" novalidate @submit="submit">
    <UAlert v-if="managedElsewhere" color="info" variant="subtle" icon="i-lucide-lock" :title="t('products.managed.title')" :description="t(`products.managed.${managedElsewhere}`)" data-testid="product-managed-elsewhere" />
    <UAlert v-else-if="props.product && !abilities.manage && abilities.prices" color="info" variant="subtle" icon="i-lucide-banknote" :title="t('products.form.priceOnly')" data-testid="product-price-only" />
    <UAlert v-if="alertVisible" role="alert" color="error" variant="subtle" :title="t('products.form.saveError')" :description="errorMessage" />
    <SharedFormSection panel :title="t('products.form.definition')" :description="t('products.form.definitionHint')">
      <div class="liwan-auto-grid [--liwan-auto-grid-min:20rem]">
        <UFormField :label="t('products.form.name')" name="product-name" required :error="nameError ?? errorAt('name')">
          <UInput id="product-name" v-model="name" class="w-full" :maxlength="PRODUCT_LIMITS.name" :disabled="definitionOff" required data-testid="product-name" />
        </UFormField>
        <UFormField :label="t('products.form.code')" name="product-code" :error="errorAt('code')" :help="t('products.form.codeHint')">
          <UInput id="product-code" v-model="code" dir="ltr" class="w-full" :maxlength="PRODUCT_LIMITS.code" :disabled="definitionOff" data-testid="product-code" />
        </UFormField>
        <UFormField :label="t('products.form.type')" name="product-type" :error="errorAt('type')">
          <USelect v-model="type" :items="typeItems" class="w-full" :disabled="definitionOff" data-testid="product-type" />
        </UFormField>
        <SharedMoneyField
          v-if="priceOffered"
          :model-value="priceInput"
          :label="t('products.form.price')"
          :unit="priceUnit"
          :unit-label="priceUnitLabel"
          name="product-price"
          :error="priceError ?? errorAt('list_price')"
          :submitted="attempted"
          :help="abilities.prices ? t('products.form.priceHint') : t('products.form.priceNeedsRight')"
          :disabled="priceOff"
          data-testid="product-price"
          @update:model-value="onPriceInput"
        />
        <ProductTaxField v-if="taxOffered" v-model="taxId" :taxes="props.product?.taxes" :choices="choices" :disabled="definitionOff" :error="errorAt('taxes')" />
      </div>
      <UFormField :label="t('products.form.description')" name="product-description" :error="errorAt('description')">
        <UTextarea id="product-description" v-model="description" class="w-full" :rows="3" autoresize :maxlength="PRODUCT_LIMITS.description" :disabled="definitionOff" data-testid="product-description" />
      </UFormField>
      <UFormField v-if="inventoryOffered && type === 'goods'" name="product-track-inventory" :label="t('products.form.trackInventory')" :help="t('products.form.trackInventoryHint')">
        <USwitch v-model="trackInventory" :disabled="definitionOff" :aria-label="t('products.form.trackInventory')" data-testid="product-track-inventory" />
      </UFormField>
      <UFormField v-if="policyOffered" name="product-invoice-policy" :label="t('products.form.invoicePolicy')" :help="t('products.form.invoicePolicyHint')" :error="errorAt('invoice_policy')">
        <USelect v-model="invoicePolicy" :items="policyItems" class="w-full" :disabled="definitionOff" :aria-label="t('products.form.invoicePolicy')" data-testid="product-invoice-policy" />
      </UFormField>
      <ImageUploadField v-model="image" keys="products.form.image" :stored="props.product?.has_image ?? false" :disabled="definitionOff" :error="errorAt('image')" />
    </SharedFormSection>
    <SharedFormActions>
      <UButton type="button" color="neutral" variant="outline" :to="props.backTo" :label="t('app.cancel')" />
      <UButton type="submit" color="primary" :icon="props.product ? undefined : 'i-lucide-plus'" :disabled="submitOff" :loading="pending" :label="t(props.product ? 'app.saveChanges' : 'app.create')" data-testid="product-submit" />
    </SharedFormActions>
  </UForm>
</template>
