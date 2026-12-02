import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  AppointmentResourceListSchema, AppointmentResourceSchema,
  type AppointmentResource, type AppointmentResourceCreate, type AppointmentResourcePatch,
} from '@liwan/contracts'

export interface AppointmentResourceListQuery {
  active?: 'true' | 'false'
  type?: AppointmentResource['type']
  q?: string
  limit?: number
  offset?: number
}

export const appointmentResourceKeys = {
  list: (companyId: number | undefined, query: AppointmentResourceListQuery) =>
    ['appointments', 'resources', { companyId, ...query }] as const,
}

export function useAppointmentResources(
  query: MaybeRefOrGetter<AppointmentResourceListQuery> = {},
  enabled: MaybeRefOrGetter<boolean> = true,
) {
  const { $api } = useApi()
  const { me } = useMe()
  return useQuery({
    queryKey: computed(() => appointmentResourceKeys.list(me.value?.company?.id, toValue(query))),
    enabled: computed(() => toValue(enabled) && !!me.value),
    placeholderData: keepPreviousData,
    queryFn: () => $api('/api/v1/appointments/resources', {
      query: toValue(query) as Record<string, unknown>,
      schema: AppointmentResourceListSchema,
    }),
  })
}

export type AppointmentResourceAction =
  | { action: 'create'; body: AppointmentResourceCreate }
  | { action: 'update'; id: number; body: AppointmentResourcePatch }
  | { action: 'archive'; id: number }
  | { action: 'unarchive'; id: number }

export function useAppointmentResourceMutation() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (command: AppointmentResourceAction) => {
      switch (command.action) {
        case 'create':
          return $api('/api/v1/appointments/resources', { method: 'POST', body: command.body, schema: AppointmentResourceSchema })
        case 'update':
          return $api(`/api/v1/appointments/resources/${command.id}`, { method: 'PATCH', body: command.body, schema: AppointmentResourceSchema })
        case 'archive':
          return $api(`/api/v1/appointments/resources/${command.id}/archive`, { method: 'POST', body: {}, schema: AppointmentResourceSchema })
        case 'unarchive':
          return $api(`/api/v1/appointments/resources/${command.id}/unarchive`, { method: 'POST', body: {}, schema: AppointmentResourceSchema })
      }
    },
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ['appointments', 'resources'] })
    },
  })
}
