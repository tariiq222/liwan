import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { SubscriptionsSettingsSchema, SubscriptionsSettingsUpdateSchema, type SubscriptionsSettingsUpdate } from '@liwan/contracts'
import { subscriptionsKeys } from './subscriptionsKeys'

const SETTINGS_PATH = '/api/v1/subscriptions/settings'

/** The settings are read by holders of `subscriptions.read` and of `subscriptions.settings.manage`. */
export function useSubscriptionsSettings(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const { me } = useMe()
  return useQuery({
    queryKey: computed(() => subscriptionsKeys.settings(me.value?.company?.id)),
    enabled: computed(() => toValue(enabled) && !!me.value),
    queryFn: () => $api(SETTINGS_PATH, { schema: SubscriptionsSettingsSchema }),
  })
}

/** One PUT with the revision the draft was made from; a stale revision answers 409 and the card reloads. */
export function useSaveSubscriptionsSettings() {
  const { $api } = useApi()
  const qc = useQueryClient()
  const { me } = useMe()
  return useMutation({
    mutationFn: async (body: SubscriptionsSettingsUpdate) => {
      const saved = await $api(SETTINGS_PATH, { method: 'PUT', body: SubscriptionsSettingsUpdateSchema.parse(body), schema: SubscriptionsSettingsSchema })
      qc.setQueryData(subscriptionsKeys.settings(me.value?.company?.id), saved)
      return saved
    },
  })
}
