<script setup lang="ts">
import type { SubscriptionView } from '@liwan/commercial-contracts'
import type { VendorInvoice } from '@/utils/vendorSubscriptions'
import { formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'
import { commercialErrorKey } from '@/utils/vendorCommercial'
import { cancelNowVoids } from '@/utils/vendorSubscriptions'
import { formatBusinessDate } from '@/utils/vendorTime'
import { useVendorSubscriptions } from '@/composables/useVendorSubscriptions'
// `invoices` is undefined while the customer's invoices are not offered to this account or could not be read: the panel then says what ending does without naming amounts.
const props = defineProps<{ subscription: SubscriptionView; invoices?: VendorInvoice[] }>()
const emit = defineEmits<{ done: [] }>()
const { t, locale } = useI18n(); const { can } = useVendorContext(); const api = useVendorSubscriptions(); const hydrated = useHydrated()
const open = ref(false); const reason = ref('')
const busy = ref(false); const failure = ref<string | undefined>()
const voids = computed(() => (props.invoices ? cancelNowVoids(props.invoices) : null))
const valid = computed(() => reason.value.trim().length >= 3 && reason.value.trim().length <= 1000)
const blocked = computed(() => !hydrated.value || busy.value || !can('vendor.subscriptions.manage'))
function close() { open.value = false; reason.value = ''; failure.value = undefined }
async function perform() {
  if (blocked.value || !valid.value) return
  busy.value = true; failure.value = undefined
  try { await api.cancelNow(props.subscription.id, reason.value.trim()); close(); emit('done') }
  catch (cause) { failure.value = t(commercialErrorKey(cause)) } finally { busy.value = false }
}
</script>
<template>
  <div class="space-y-3" data-testid="cancel-now" data-slot="cancel-now">
    <SharedInlineConfirm v-if="open" :title="t('vendor.customers.cancelNow.confirmTitle')" :description="t('vendor.customers.cancelNow.hint')" :confirm-label="t('vendor.customers.cancelNow.confirm')" color="error" :pending="busy" :disabled="blocked || !valid" @confirm="perform" @cancel="close">
      <div class="mt-3 space-y-3">
        <template v-if="voids">
          <p v-if="voids.total" class="text-sm font-medium" data-testid="cancel-now-voided">{{ t('vendor.customers.cancelNow.voided', { count: voids.count, total: formatCommercialMoney(voids.total, locale) }, voids.count) }}</p>
          <p v-else class="text-sm text-muted" data-testid="cancel-now-voided">{{ t('vendor.customers.cancelNow.voidedNone') }}</p>
          <UAlert v-if="voids.used" color="warning" variant="subtle" icon="i-lucide-triangle-alert" data-testid="cancel-now-used"
            :description="t('vendor.customers.cancelNow.used', { period: `${formatBusinessDate(voids.used.period_start)} → ${formatBusinessDate(voids.used.period_end)}`, amount: formatCommercialMoney(voids.used.total, locale) })" />
        </template>
        <UFormField :label="t('vendor.customers.cancelNow.reason')" required><UTextarea v-model="reason" :maxlength="1000" :disabled="blocked" class="w-full" /></UFormField>
        <UAlert v-if="failure" color="error" variant="subtle" role="alert" :title="failure" />
      </div>
    </SharedInlineConfirm>
    <UButton v-else color="error" variant="outline" size="sm" icon="i-lucide-circle-slash" :disabled="blocked" data-testid="cancel-now-action" @click="open = true">{{ t('vendor.customers.cancelNow.action') }}</UButton>
  </div>
</template>
