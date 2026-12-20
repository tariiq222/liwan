<script setup lang="ts">
import type { FinancePartnerDetail } from '@/composables/finance/useFinancePartners'

// The partner record's facts as the aside PropertiesPanel. A missing value is the row's empty form (a dash, spoken as "no value");
// tax and registration numbers read left to right inside the Arabic page. Fiscal position rows show only when the caller reads taxes.
defineProps<{ partner: FinancePartnerDetail }>()
const { t } = useI18n()
const { can } = useAccess()
const canReadTaxes = computed(() => can('finance.taxes.read'))
</script>

<template>
  <SharedPropertiesPanel>
    <SharedPropertyRow v-if="partner.vat" :label="t('finance.partners.form.vat')"><bdi dir="ltr">{{ partner.vat }}</bdi></SharedPropertyRow>
    <SharedPropertyRow v-else :label="t('finance.partners.form.vat')" />
    <SharedPropertyRow v-if="partner.company_registry" :label="t('finance.partners.form.companyRegistry')"><bdi dir="ltr">{{ partner.company_registry }}</bdi></SharedPropertyRow>
    <SharedPropertyRow v-else :label="t('finance.partners.form.companyRegistry')" />
    <SharedPropertyRow :label="t('finance.partners.form.street')" :value="partner.street" />
    <SharedPropertyRow :label="t('finance.partners.form.city')" :value="partner.city" />
    <SharedPropertyRow :label="t('finance.partners.form.state')" :value="partner.state?.name" />
    <SharedPropertyRow :label="t('finance.partners.form.country')" :value="partner.country?.name" />
    <SharedPropertyRow :label="t('finance.partners.form.nonResident')" data-testid="finance-partner-non-resident-row">
      <SharedStatusBadge size="sm" :tone="partner.non_resident ? 'warning' : 'neutral'" :label="t(partner.non_resident ? 'finance.partners.form.nonResidentYes' : 'finance.partners.form.nonResidentNo')" />
      <p class="mt-1 text-xs text-muted">{{ t('finance.partners.form.nonResidentShared') }}</p>
    </SharedPropertyRow>
    <SharedPropertyRow
      v-if="canReadTaxes"
      :label="t('finance.partners.form.fiscalPositionEffective')"
      data-testid="finance-partner-effective-fiscal-position"
    >
      <div v-if="partner.effective_fiscal_position" class="flex flex-wrap items-center gap-1.5">
        <NuxtLink
          :to="`/settings/apps/finance/fiscal-positions/${partner.effective_fiscal_position.id}`"
          class="font-medium text-primary hover:underline"
        >
          {{ partner.effective_fiscal_position.name }}
        </NuxtLink>
        <SharedStatusBadge
          size="sm"
          :tone="partner.fiscal_position_override ? 'info' : 'neutral'"
          :label="t(partner.fiscal_position_override ? 'finance.partners.form.fiscalPositionModeManual' : 'finance.partners.form.fiscalPositionModeAuto')"
        />
      </div>
      <span v-else class="text-muted">{{ t('finance.partners.form.fiscalPositionAuto') }}</span>
    </SharedPropertyRow>
    <SharedPropertyRow
      v-if="canReadTaxes && partner.fiscal_position_override"
      :label="t('finance.partners.form.fiscalPositionOverride')"
      data-testid="finance-partner-fiscal-position-override"
    >
      <NuxtLink
        :to="`/settings/apps/finance/fiscal-positions/${partner.fiscal_position_override.id}`"
        class="font-medium text-primary hover:underline"
      >
        {{ partner.fiscal_position_override.name }}
      </NuxtLink>
    </SharedPropertyRow>
  </SharedPropertiesPanel>
</template>
