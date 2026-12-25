import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  AppointmentReasonListSchema, AppointmentReasonSchema,
  type AppointmentBookingCancel, type AppointmentReasonCreate, type AppointmentReasonListQuery, type AppointmentReasonPatch,
} from '@liwan/contracts'

export const appointmentReasonKeys = {
  list: (companyId: number | undefined, query: AppointmentReasonListQuery) =>
    ['appointments', 'reasons', { companyId, ...query }] as const,
}

export function useAppointmentReasons(
  query: MaybeRefOrGetter<AppointmentReasonListQuery> = {},
  enabled: MaybeRefOrGetter<boolean> = true,
) {
  const { $api } = useApi()
  const { me } = useMe()
  return useQuery({
    queryKey: computed(() => appointmentReasonKeys.list(me.value?.company?.id, toValue(query))),
    enabled: computed(() => toValue(enabled) && !!me.value),
    placeholderData: keepPreviousData,
    queryFn: () => $api('/api/v1/appointments/reasons', {
      query: toValue(query) as Record<string, unknown>,
      schema: AppointmentReasonListSchema,
    }),
  })
}

export type AppointmentReasonAction =
  | { action: 'create'; body: AppointmentReasonCreate }
  | { action: 'update'; id: number; body: AppointmentReasonPatch }
  | { action: 'archive'; id: number }
  | { action: 'unarchive'; id: number }

export function useAppointmentReasonMutation() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (command: AppointmentReasonAction) => {
      switch (command.action) {
        case 'create':
          return $api('/api/v1/appointments/reasons', { method: 'POST', body: command.body, schema: AppointmentReasonSchema })
        case 'update':
          return $api(`/api/v1/appointments/reasons/${command.id}`, { method: 'PATCH', body: command.body, schema: AppointmentReasonSchema })
        case 'archive':
          return $api(`/api/v1/appointments/reasons/${command.id}/archive`, { method: 'POST', body: {}, schema: AppointmentReasonSchema })
        case 'unarchive':
          return $api(`/api/v1/appointments/reasons/${command.id}/unarchive`, { method: 'POST', body: {}, schema: AppointmentReasonSchema })
      }
    },
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ['appointments', 'reasons'] })
    },
  })
}

/** A cancel reason is required only while the company setting is on and at least one active cancel reason exists. */
export function isCancelReasonRequired(settingOn: boolean | undefined, activeReasons: readonly { id: number }[]): boolean {
  return Boolean(settingOn) && activeReasons.length > 0
}

/** Whether staff may submit the cancel confirmation for the current setting and chosen reason. */
export function canSubmitBookingCancel(
  settingOn: boolean | undefined,
  activeReasons: readonly { id: number }[],
  reasonId: number | undefined,
): boolean {
  return !isCancelReasonRequired(settingOn, activeReasons) || reasonId !== undefined
}

/** The request body for `POST /api/v1/appointments/bookings/{id}/cancel`. */
export function bookingCancelBody(reasonId: number | undefined): AppointmentBookingCancel {
  return reasonId === undefined ? {} : { reason_id: reasonId }
}
