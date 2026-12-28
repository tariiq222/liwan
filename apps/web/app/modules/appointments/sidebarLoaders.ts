import { AppointmentBookingListSchema } from '@liwan/contracts'
import { localIsoDay } from '@liwan/ui/app/utils/formatDate'
import type { AppSearchApi } from '../types'

export async function loadAppointmentCounts(api: AppSearchApi) {
  const today = localIsoDay()
  const result = await api('/api/v1/appointments/bookings', {
    query: { from: today, to: today, limit: 1 },
    schema: AppointmentBookingListSchema,
  })
  return { 'appointments-bookings': result.total }
}
