import { ref } from 'vue'
import type { PurchaseSettings, PurchaseSettingsPatch } from '@liwan/contracts'
import { ApiError } from '../useApi'
import { useSettingsForm } from '../settings/useSettingsForm'
import { useSavePurchaseSettings } from './usePurchaseSettings'

type PurchaseSettingField = keyof Omit<PurchaseSettingsPatch, 'revision'>

/** What a 422 refused: the field it names, its code and its details, so the card shows the refusal at the field. */
export interface PurchaseRefusal { field: string; code: string; details?: Record<string, unknown> }

/**
 * The draft of one purchase settings card: it holds and saves only `fields`, with the revision the page knows.
 * `refusal` names what a 422 refused, until the next save.
 */
export function usePurchaseSettingsCard<Field extends PurchaseSettingField>(fields: readonly Field[], options: { settings: () => PurchaseSettings; reload: () => Promise<PurchaseSettings> }) {
  const { mutateAsync: saveSettings } = useSavePurchaseSettings()
  const read = (settings: PurchaseSettings) => Object.fromEntries(fields.map(field => [field, settings[field]])) as Pick<PurchaseSettings, Field>
  const refusal = ref<PurchaseRefusal | null>(null)
  const form = useSettingsForm({
    source: options.settings,
    read,
    save: async (draft, latest) => {
      refusal.value = null
      try {
        return await saveSettings({ ...draft, revision: latest.revision })
      } catch (error) {
        if (error instanceof ApiError && error.status === 422 && error.field) refusal.value = { field: error.field, code: error.code, details: error.details }
        throw error
      }
    },
    reload: options.reload,
  })
  return { ...form, refusal }
}
