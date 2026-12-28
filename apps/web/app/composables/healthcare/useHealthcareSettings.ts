import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { HealthcareSettingsPatchSchema, HealthcareSettingsSchema, type HealthcareSettingsPatch } from '@liwan/contracts'

const PATH = '/api/v1/healthcare/settings'

/** The key belongs to the user and company it was read for: another identity never sees these values. */
function useSettingsKey() {
  const { me } = useMe()
  return computed(() => ['healthcare', 'settings', me.value?.id, me.value?.company.id])
}

export function useHealthcareSettings(enabled: MaybeRefOrGetter<boolean>) {
  const { $api } = useApi()
  const { me } = useMe()
  return useQuery({
    queryKey: useSettingsKey(),
    enabled: computed(() => !!me.value && toValue(enabled)),
    queryFn: ({ signal }) => $api(PATH, { schema: HealthcareSettingsSchema, signal }),
  })
}

export function useUpdateHealthcareSettings() {
  const { $api } = useApi()
  const queryClient = useQueryClient()
  const key = useSettingsKey()
  return useMutation({
    // The answer belongs to the identity that saved, which may have moved on when it arrives.
    onMutate: () => key.value,
    mutationFn: (body: HealthcareSettingsPatch) => $api(PATH, { method: 'PATCH', body: HealthcareSettingsPatchSchema.parse(body), schema: HealthcareSettingsSchema }),
    onSuccess: async (saved, _body, savedKey) => {
      if (!savedKey) return
      // An earlier focus refetch must not overwrite the authoritative write response.
      await queryClient.cancelQueries({ queryKey: savedKey, exact: true })
      queryClient.setQueryData(savedKey, saved)
    },
  })
}
