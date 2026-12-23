import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  IntakeListSchema,
  IntakeSchema,
  RequestTypeListSchema,
  RequestTypeSchema,
  type IntakeCreate,
  type IntakeUpdate,
  type RequestTypeCode,
  type RequestTypeUpdate,
} from '@liwan/contracts'
import { helpdeskKeys } from './helpdeskKeys'

// The product intake settings: the intakes an integration key opens tickets through, and what a tenant decides about each
// of the five request types. Both lists live under `['helpdesk', 'settings']`, so a save refetches them with the rest.
export function useHelpdeskIntakes(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const { me } = useMe()
  return useQuery({
    queryKey: computed(() => helpdeskKeys.intakes(me.value?.company.id)),
    enabled: computed(() => Boolean(toValue(enabled))),
    queryFn: () => $api('/api/v1/helpdesk/intakes', { schema: IntakeListSchema }),
  })
}

export function useCreateHelpdeskIntake() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: IntakeCreate) => $api('/api/v1/helpdesk/intakes', { method: 'POST', body, schema: IntakeSchema }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['helpdesk', 'settings'] }),
  })
}

export function useUpdateHelpdeskIntake() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (args: { id: number; body: IntakeUpdate }) => $api(`/api/v1/helpdesk/intakes/${args.id}`, {
      method: 'PATCH', body: args.body, schema: IntakeSchema,
    }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['helpdesk', 'settings'] }),
  })
}

export function useHelpdeskRequestTypes(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const { me } = useMe()
  return useQuery({
    queryKey: computed(() => helpdeskKeys.requestTypes(me.value?.company.id)),
    enabled: computed(() => Boolean(toValue(enabled))),
    queryFn: () => $api('/api/v1/helpdesk/request-types', { schema: RequestTypeListSchema }),
  })
}

export function useUpdateHelpdeskRequestType() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (args: { code: RequestTypeCode; body: RequestTypeUpdate }) => $api(`/api/v1/helpdesk/request-types/${args.code}`, {
      method: 'PATCH', body: args.body, schema: RequestTypeSchema,
    }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['helpdesk', 'settings'] }),
  })
}
