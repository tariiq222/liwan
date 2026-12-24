import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { SupportAccessPatchSchema, SupportAccessSchema, type SupportAccessPatch } from '@liwan/contracts'

export function useSupportAccess(enabled: MaybeRefOrGetter<boolean>) {
  const { $api } = useApi()
  const { me } = useMe()
  return useQuery({
    queryKey: computed(() => ['access', 'support', me.value?.id, me.value?.company.id]),
    enabled: computed(() => !!me.value && toValue(enabled)),
    queryFn: ({ signal }) => $api('/api/v1/admin/support-access', { schema: SupportAccessSchema, signal }),
  })
}

export function useUpdateSupportAccess() {
  const { $api } = useApi()
  const { me } = useMe()
  const queryClient = useQueryClient()
  return useMutation({
    gcTime: 0,
    mutationFn: (body: SupportAccessPatch) => $api('/api/v1/admin/support-access', { method: 'PATCH', body: SupportAccessPatchSchema.parse(body), schema: SupportAccessSchema }),
    onSuccess: (access) => {
      queryClient.setQueryData(['access', 'support', me.value?.id, me.value?.company.id], access)
      // The self-grant policy shares this version: read it again, or its next save answers 409.
      return queryClient.invalidateQueries({ queryKey: ['access', 'policy'] })
    },
  })
}
