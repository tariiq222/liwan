<script setup lang="ts">
import type { Agreement, CatalogRelease } from '@liwan/commercial-contracts'
import { cadenceLabel, formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'
import { appName, sar } from '@/utils/vendorCommercial'
import { formatAgreedStorage } from '@/utils/storage'
import { formatBusinessDate } from '@/utils/vendorTime'
// What was agreed, read-only: an agreement can be edited only while it is a draft.
const props = defineProps<{ agreement: Agreement; release: CatalogRelease | undefined }>()
const { t, locale } = useI18n()
const terms = computed(() => props.agreement.terms)
const apps = computed(() => terms.value.apps.map(id => { const app = props.release?.applications.find(a => a.id === id); return app ? appName(app, locale.value) : id }))
const amount = (minor: number) => formatCommercialMoney(sar(minor), locale.value)
</script>
<template>
  <SharedPropertiesPanel :title="t('vendor.agreements.termsTitle')" data-testid="agreement-terms">
    <SharedPropertyRow :label="t('vendor.agreements.fields.apps')" :value="apps.length ? apps.join(t('vendor.agreements.separator')) : t('vendor.agreements.baseAppsOnly')" />
    <SharedPropertyRow :label="t('vendor.agreements.fields.users')" :value="terms.users" />
    <SharedPropertyRow :label="t('vendor.processLog.fields.storage_mb')"><bdi dir="ltr">{{ formatAgreedStorage(terms.storage_mb) }}</bdi></SharedPropertyRow>
    <SharedPropertyRow :label="t('vendor.agreements.fields.branches')" :value="terms.extra_branches" />
    <SharedPropertyRow :label="t('vendor.agreements.fields.ai')" :value="terms.ai_allowance_units ?? t('vendor.agreements.fields.aiDefault')" />
    <SharedPropertyRow :label="t('vendor.agreements.fields.recurring')"><bdi dir="ltr" class="tabular-nums">{{ amount(terms.recurring_minor) }}</bdi> · {{ cadenceLabel(terms.cadence, t) }}</SharedPropertyRow>
    <SharedPropertyRow :label="t('vendor.agreements.fields.setupFee')"><bdi dir="ltr" class="tabular-nums">{{ amount(terms.setup_fee_minor) }}</bdi></SharedPropertyRow>
    <SharedPropertyRow v-if="terms.term_months !== null" :label="t('vendor.agreements.fields.termMonths')" :value="terms.term_months" />
    <SharedPropertyRow v-if="terms.end_date" :label="t('vendor.agreements.fields.endDate')"><bdi dir="ltr">{{ formatBusinessDate(terms.end_date) }}</bdi></SharedPropertyRow>
    <SharedPropertyRow :label="t('vendor.agreements.fields.trialDays')" :value="terms.trial_days" />
    <SharedPropertyRow :label="t('vendor.agreements.seller')" :value="agreement.seller?.display_name ?? t('vendor.agreements.beforeAgreements')" />
    <SharedPropertyRow v-if="agreement.issued_at" :label="t('vendor.agreements.issuedAt')"><bdi dir="ltr">{{ formatBusinessDate(agreement.issued_at) }}</bdi></SharedPropertyRow>
  </SharedPropertiesPanel>
</template>
