<script setup lang="ts">
import type { AiProviderMode, AiSettings } from '@liwan/contracts'
import { useSaveAiSettings } from '@/composables/ai/useAiSettings'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'

// Whose provider account runs the tenant's AI: the platform's, or the tenant's own key (set in the card below). A save
// carries the revision the draft was read from; another session's save first answers 409 and the card locks until reloaded.
// The choice is the customer's own, so the vendor support account sees it read-only.
const props = defineProps<{ settings: AiSettings; reloadSettings: () => Promise<AiSettings> }>()
const { t } = useI18n()
const { mayDecide, can } = useAccess()
const canWrite = computed(() => can('ai.settings.manage'))
const hydrated = useHydrated()
const toast = useToast()
const { mutateAsync: saveSettings } = useSaveAiSettings()

const { draft, state, save, revert, reload } = useSettingsForm<AiSettings, { provider_mode: AiProviderMode }>({
  source: () => props.settings,
  read: settings => ({ provider_mode: settings.provider_mode }),
  save: async (values, latest) => {
    if (!canWrite.value) return latest
    const saved = await saveSettings({ provider_mode: values.provider_mode, revision: latest.revision })
    toast.add({ title: t('ai.settings.saved'), color: 'success' })
    return saved
  },
  reload: () => props.reloadSettings(),
})
const locked = computed(() => !canWrite.value || !mayDecide.value || !hydrated.value || state.value.saving || state.value.reloading)
const modes = computed(() => (['platform', 'tenant_key'] as const).map(value => ({ value, label: t(`ai.settings.provider.mode.${value}`) })))
</script>

<template>
  <SharedSettingsCard id="provider" v-bind="state" :title="t('ai.settings.provider.title')" :description="t('ai.settings.provider.hint')" :can-edit="mayDecide && canWrite" data-testid="ai-settings-provider" @save="save" @revert="revert" @reload="reload">
    <div class="liwan-auto-grid liwan-field-grid liwan-setting-fields">
      <UFormField :label="t('ai.settings.provider.mode.label')" name="provider_mode" :help="t(`ai.settings.provider.mode.${draft.provider_mode}Hint`)">
        <USelect id="ai-provider-mode" v-model="draft.provider_mode" class="w-full" :items="modes" :disabled="locked" :aria-label="t('ai.settings.provider.mode.label')" />
      </UFormField>
    </div>
  </SharedSettingsCard>
</template>
