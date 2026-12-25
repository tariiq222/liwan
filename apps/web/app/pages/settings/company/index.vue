<script setup lang="ts">
import BrandingForm from '@/components/settings/BrandingForm.vue'
import CompanyHeaderCard from '@/components/settings/CompanyHeaderCard.vue'
import CompanyProfileForm from '@/components/settings/CompanyProfileForm.vue'
import CompanyTaxCard from '@/components/settings/CompanyTaxCard.vue'
import { useBrandingAdmin } from '@/composables/useBrandingAdmin'
import { useCompanyProfile } from '@/composables/useCompanyProfile'
import { useCompanyTax } from '@/composables/useCompanyTax'

// The company & identity domain: two calm tabs (Profile & Identity, Settings) keeping every card mounted via v-show so
// unsaved drafts survive tab switches and SharedSettingsSaveBar saves and reveals across tabs. The establishment tax
// card exists only while the server carries `company_tax.enabled`; then it owns the VAT registration switch.
const { t } = useI18n()
const { parts, shows, tabItems, inTab } = useSettingsPage('company')
const { title, description, icon } = useSettingsDomain('company')
const showsProfile = computed(() => shows('profile') || shows('address') || shows('contact'))
const cardIds = computed(() => ['profile', 'address', 'contact'].filter(shows))
const { data: profile, isLoading, error, refetch } = useCompanyProfile(showsProfile)
// The part is registered behind the server's derived `company_tax.enabled`, so without that key it is absent here and the
// profile keeps its VAT switch.
const taxShown = computed(() => shows('tax'))
const tax = useCompanyTax(taxShown)
// The card itself owns the VAT switch only once it renders; while it loads or fails the profile keeps its control.
const taxReady = computed(() => taxShown.value && !!tax.data.value)
const { data: branding, isLoading: brandingLoading, error: brandingError, refetch: refetchBranding } = useBrandingAdmin(() => shows('branding'))
async function reloadTax() {
  const result = await tax.refetch()
  if (result.isError) throw result.error
  if (!result.data) throw new Error(t('errors.generic'))
  return result.data
}
</script>

<template>
  <SharedSettingsPage>
    <SharedPageHeader :title="title" :description="description" :icon="icon" />
    <SharedForbiddenState v-if="!parts.length" :description="t('settings.forbidden')" />
    <template v-else>
      <SharedRouteTabs v-if="tabItems.length" :items="tabItems" :ariaLabel="t('settings.domains.company.title')" />
      <div v-if="showsProfile" v-show="cardIds.some(inTab)" class="grid gap-(--liwan-gap-section)">
        <!-- A card carries its own anchor; until it renders (loading or a failed load) an empty target keeps direct links working. -->
        <template v-if="!profile">
          <span v-for="id in cardIds" :id="id" :key="id" class="liwan-settings-anchor block h-0" />
        </template>
        <SharedPageState :loading="isLoading" :error="error" @retry="refetch()">
          <template v-if="profile">
            <CompanyHeaderCard v-if="shows('profile')" :profile="profile" />
            <CompanyProfileForm v-if="shows('profile')" :profile="profile" section="profile" :tax-owns-vat="taxReady" />
            <CompanyProfileForm v-if="shows('address')" :profile="profile" section="address" />
            <CompanyProfileForm v-if="shows('contact')" :profile="profile" section="contact" />
          </template>
        </SharedPageState>
      </div>
      <div v-if="taxShown || shows('branding')" v-show="(taxShown && inTab('tax')) || (shows('branding') && inTab('branding'))" class="grid gap-(--liwan-gap-section)">
        <template v-if="taxShown">
          <CompanyTaxCard v-if="tax.data.value" :tax="tax.data.value" :vat-number="profile ? (profile.vat ?? null) : undefined" :reload-tax="reloadTax" />
          <!-- The card carries the anchor once it exists; until then a target keeps a direct link to #tax landing here. -->
          <div v-else id="tax" class="liwan-settings-anchor">
            <SharedPageState :loading="tax.isLoading.value" :error="tax.error.value" :empty="false" @retry="tax.refetch()" />
          </div>
        </template>
        <template v-if="shows('branding')">
          <span v-if="!branding" id="branding" class="liwan-settings-anchor block h-0" />
          <SharedPageState :loading="brandingLoading" :error="brandingError" @retry="refetchBranding()">
            <BrandingForm v-if="branding" :branding="branding" :company-id="profile?.id" :company-name="profile?.name" :logo-url="profile?.logo_url" />
          </SharedPageState>
        </template>
      </div>
    </template>
  </SharedSettingsPage>
</template>
