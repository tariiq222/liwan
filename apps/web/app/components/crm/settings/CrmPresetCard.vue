<script setup lang="ts">
import type { CrmPreset, CrmSettings } from '@liwan/contracts'
import { useCrmSettingsCard } from '@/composables/crm/useCrmSettingsCard'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'

// A preset sets the price policy and the visibility in one step, so an account kept off those settings applies none.
const props = defineProps<{ settings: CrmSettings; canEdit: boolean; reloadSettings: () => Promise<CrmSettings> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { locked: supportLocked, reason: supportReason } = useApprovalSettingsLock()
const editable = computed(() => props.canEdit && !supportLocked.value)
const { draft, state, save, revert, reload } = useCrmSettingsCard({
  settings: () => props.settings,
  read: ({ preset }) => ({ preset }),
  toPatch: ({ preset }) => ({ preset }),
  reload: () => props.reloadSettings(),
})
const confirming = ref(false)
// Choosing the current preset again (or a reload) leaves nothing to confirm.
watch(() => state.value.dirty, dirty => { if (!dirty) confirming.value = false })
const locked = computed(() => !hydrated.value || !editable.value || state.value.saving || state.value.reloading)
const labels = computed<Record<CrmPreset, { label: string; hint: string }>>(() => ({
  general: { label: t('crm.settings.preset.general'), hint: t('crm.settings.preset.generalHint') },
  phone_packages: { label: t('crm.settings.preset.phonePackages'), hint: t('crm.settings.preset.phonePackagesHint') },
  professional_services: { label: t('crm.settings.preset.professionalServices'), hint: t('crm.settings.preset.professionalServicesHint') },
  projects_contracts: { label: t('crm.settings.preset.projectsContracts'), hint: t('crm.settings.preset.projectsContractsHint') },
  education: { label: t('crm.settings.preset.education'), hint: t('crm.settings.preset.educationHint') },
}))
const items = computed(() => props.settings.options.preset.map(value => ({ value, label: labels.value[value].label })))
async function apply() {
  await save()
  confirming.value = false
}
</script>

<template>
  <SharedSettingsCard id="preset" v-bind="state" :title="t('crm.settings.preset.title')" :description="supportReason ?? t('crm.settings.preset.hint')" :can-edit="editable" :save-label="t('crm.settings.preset.apply')" @save="confirming = true" @revert="revert" @reload="reload">
    <div class="liwan-auto-grid liwan-field-grid liwan-setting-fields">
      <UFormField :label="t('crm.settings.preset.choose')" name="crm-preset" :help="labels[draft.preset].hint">
        <USelect id="crm-preset" v-model="draft.preset" class="w-full" :items="items" :disabled="locked" />
      </UFormField>
    </div>
    <SharedInlineConfirm
      v-if="confirming && state.dirty"
      color="warning"
      :title="t('crm.settings.preset.confirmTitle', { name: labels[draft.preset].label })"
      :description="t('crm.settings.preset.confirmBody')"
      :confirm-label="t('crm.settings.preset.apply')"
      :pending="state.saving"
      @cancel="confirming = false"
      @confirm="apply"
    />
  </SharedSettingsCard>
</template>
