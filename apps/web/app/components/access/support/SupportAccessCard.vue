<script setup lang="ts">
import type { SupportAccess } from '@liwan/contracts'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'
import { useUpdateSupportAccess } from '@/composables/useSupportAccess'
import { accessSaveError } from '@/utils/accessErrors'

// What the customer lets the vendor support account do. One card and one route for every support switch: each is a row
// here and a field of the saved draft.
const props = defineProps<{ access: SupportAccess; canEdit: boolean; reloadAccess: () => Promise<SupportAccess> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const update = useUpdateSupportAccess()
const { draft, state, save, revert, reload } = useSettingsForm({
  source: () => props.access,
  read: ({ support_access_enabled, approval_settings }) => ({ support_access_enabled, approval_settings }),
  save: async (values, latest) => {
    try {
      return await update.mutateAsync({ ...values, expected_version: latest.version })
    } catch (error) {
      throw accessSaveError(error, t)
    }
  },
  reload: () => props.reloadAccess(),
})
const locked = computed(() => !hydrated.value || !props.canEdit || state.value.saving || state.value.reloading || state.value.conflict)
</script>

<template>
  <SharedSettingsCard id="support-access" v-bind="state" :title="t('access.supportAccess.title')" :description="t('access.supportAccess.description')" :can-edit="canEdit" @save="save" @revert="revert" @reload="reload">
    <SharedSettingRow :label="t('access.supportAccess.enabled')" :description="t('access.supportAccess.enabledHint')">
      <USwitch v-model="draft.support_access_enabled" :aria-label="t('access.supportAccess.enabled')" :disabled="locked" data-testid="support-access-enabled" />
    </SharedSettingRow>
    <SharedSettingRow :label="t('access.supportAccess.approvalSettings')" :description="t('access.supportAccess.approvalSettingsHint')">
      <USwitch v-model="draft.approval_settings" :aria-label="t('access.supportAccess.approvalSettings')" :disabled="locked" data-testid="support-approval-settings" />
    </SharedSettingRow>
  </SharedSettingsCard>
</template>
