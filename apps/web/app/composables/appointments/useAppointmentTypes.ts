import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  AppointmentTypeListSchema, AppointmentTypeSchema,
  type AppointmentTypeCreate, type AppointmentTypePatch,
} from '@liwan/contracts'

export interface AppointmentTypeListQuery {
  active?: 'true' | 'false'
  limit?: number
  offset?: number
}

export const appointmentTypeKeys = {
  list: (companyId: number | undefined, query: AppointmentTypeListQuery) =>
    ['appointments', 'types', { companyId, ...query }] as const,
  detail: (companyId: number | undefined, id: number) =>
    ['appointments', 'type', { companyId, id }] as const,
}

export function useAppointmentTypes(
  query: MaybeRefOrGetter<AppointmentTypeListQuery> = {},
  enabled: MaybeRefOrGetter<boolean> = true,
) {
  const { $api } = useApi()
  const { me } = useMe()
  return useQuery({
    queryKey: computed(() => appointmentTypeKeys.list(me.value?.company?.id, toValue(query))),
    enabled: computed(() => toValue(enabled) && !!me.value),
    placeholderData: keepPreviousData,
    queryFn: () => $api('/api/v1/appointments/types', {
      query: toValue(query) as Record<string, unknown>,
      schema: AppointmentTypeListSchema,
    }),
  })
}

export function useAppointmentType(
  id: MaybeRefOrGetter<number | null>,
  enabled: MaybeRefOrGetter<boolean> = true,
) {
  const { $api } = useApi()
  const { me } = useMe()
  const typeId = computed(() => toValue(id))
  return useQuery({
    queryKey: computed(() => appointmentTypeKeys.detail(me.value?.company?.id, typeId.value ?? 0)),
    enabled: computed(() => toValue(enabled) && !!me.value && !!typeId.value && typeId.value > 0),
    queryFn: () => $api(`/api/v1/appointments/types/${typeId.value}`, { schema: AppointmentTypeSchema }),
  })
}

export type AppointmentTypeAction =
  | { action: 'create'; body: AppointmentTypeCreate }
  | { action: 'update'; id: number; body: AppointmentTypePatch }
  | { action: 'archive'; id: number }
  | { action: 'unarchive'; id: number }

export function useAppointmentTypeMutation() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (command: AppointmentTypeAction) => {
      switch (command.action) {
        case 'create':
          return $api('/api/v1/appointments/types', { method: 'POST', body: command.body, schema: AppointmentTypeSchema })
        case 'update':
          return $api(`/api/v1/appointments/types/${command.id}`, { method: 'PATCH', body: command.body, schema: AppointmentTypeSchema })
        case 'archive':
          return $api(`/api/v1/appointments/types/${command.id}/archive`, { method: 'POST', body: {}, schema: AppointmentTypeSchema })
        case 'unarchive':
          return $api(`/api/v1/appointments/types/${command.id}/unarchive`, { method: 'POST', body: {}, schema: AppointmentTypeSchema })
      }
    },
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ['appointments', 'types'] })
      await qc.invalidateQueries({ queryKey: ['appointments', 'type'] })
    },
  })
}
