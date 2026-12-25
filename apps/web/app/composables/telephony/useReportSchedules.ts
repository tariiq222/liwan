import { useQuery } from '@tanstack/vue-query'
import { TelephonyReportScheduleListSchema } from '@liwan/contracts'
import { canUse, hasFeature } from '../../modules/registry'
import { fetchAllPages } from '../../utils/pagedList'
import { canView, mayDecide } from '../../utils/accessPolicy'

/** The schedules are listed while telephony is readable; making or changing one is `useReportScheduleAccess`, never
 * vendor support's: only its owner sees a schedule, so the customer could not stop its mail. */
export function useReportScheduleViewAccess() {
  const { me } = useMe()
  return computed(() => canView(me.value, 'telephony.use') && canView(me.value, 'telephony.supervise') && hasFeature(me.value, 'telephony.queues'))
}
export function useReportScheduleAccess() {
  const { me } = useMe()
  const view = useReportScheduleViewAccess()
  return computed(() => view.value && mayDecide(me.value) && canUse(me.value, 'telephony.use') && canUse(me.value, 'telephony.supervise'))
}
export function useReportSchedules(enabled: { readonly value: boolean }) {
  const { $api } = useApi()
  return useQuery({
    queryKey: ['telephony', 'report-schedules'], enabled: computed(() => enabled.value),
    queryFn: ({ signal }) => fetchAllPages(offset => $api('/api/v1/telephony/report-schedules', { query: { limit: 100, offset }, schema: TelephonyReportScheduleListSchema, signal }), signal),
  })
}
