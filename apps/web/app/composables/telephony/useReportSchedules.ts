import { useQuery } from '@tanstack/vue-query'
import { TelephonyReportScheduleListSchema } from '@liwan/contracts'
import { canUse, hasFeature } from '../../modules/registry'
import { fetchAllPages } from '../../utils/pagedList'

export function useReportScheduleAccess() {
  const { me } = useMe()
  return computed(() => Boolean(me.value?.capabilities.includes('telephony.use') && me.value.capabilities.includes('telephony.supervise')) && canUse(me.value, 'telephony.use') && canUse(me.value, 'telephony.supervise') && hasFeature(me.value, 'telephony.queues'))
}
export function useReportSchedules(enabled: { readonly value: boolean }) {
  const { $api } = useApi()
  return useQuery({
    queryKey: ['telephony', 'report-schedules'], enabled: computed(() => enabled.value),
    queryFn: ({ signal }) => fetchAllPages(offset => $api('/api/v1/telephony/report-schedules', { query: { limit: 100, offset }, schema: TelephonyReportScheduleListSchema, signal }), signal),
  })
}
