import { ref } from 'vue'
import type { SubscriptionsSettings, SubscriptionsSettingsUpdate } from '@liwan/contracts'
import { ApiError } from '../useApi'
import { useSettingsForm } from '../settings/useSettingsForm'
import { useSaveSubscriptionsSettings } from './useSubscriptionsSettings'

type SettingField = keyof Omit<SubscriptionsSettingsUpdate, 'revision'>

/**
 * The draft of one subscriptions settings card: it holds and saves only `fields`, with the revision the page knows.
 * `refusedField` names the field a 422 refused, so the card shows the refusal at it.
 */
export function useSubscriptionsSettingsCard<Field extends SettingField>(fields: readonly Field[], options: { settings: () => SubscriptionsSettings; reload: () => Promise<SubscriptionsSettings> }) {
  const { mutateAsync: saveSettings } = useSaveSubscriptionsSettings()
  const read = (settings: SubscriptionsSettings) => Object.fromEntries(fields.map(field => [field, settings[field]])) as Pick<SubscriptionsSettings, Field>
  const refusedField = ref<string | null>(null)
  const form = useSettingsForm({
    source: options.settings,
    read,
    save: async (draft, latest) => {
      refusedField.value = null
      try {
        return await saveSettings({ ...draft, revision: latest.revision })
      } catch (error) {
        if (error instanceof ApiError && error.status === 422 && error.field) refusedField.value = error.field
        throw error
      }
    },
    reload: options.reload,
  })
  return { ...form, refusedField }
}
