import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { useQuery } from '@tanstack/vue-query'
import { AppointmentCombinationListSchema, type AppointmentCombination } from '@liwan/contracts'

/** Existing, company-accessible combinations offered by the appointment type editor. */
export function useAppointmentCombinations(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const { me } = useMe()
  return useQuery({
    queryKey: computed(() => ['appointments', 'combinations', { companyId: me.value?.company?.id }]),
    enabled: computed(() => toValue(enabled) && !!me.value),
    queryFn: async () => {
      const items: AppointmentCombination[] = []
      let offset = 0
      let total = 0
      do {
        const page = await $api('/api/v1/appointments/combinations', {
          query: { active: 'true', limit: 200, offset }, schema: AppointmentCombinationListSchema,
        })
        items.push(...page.items)
        total = page.total
        offset += page.items.length
        if (!page.items.length) break
      } while (offset < total)
      return { items, total }
    },
  })
}
