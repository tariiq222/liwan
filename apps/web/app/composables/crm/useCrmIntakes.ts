import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  CrmIntakeListSchema,
  CrmIntakeSchema,
  type CrmIntake,
  type CrmIntakeCreate,
  type CrmIntakeList,
  type CrmIntakePatch,
} from '@liwan/contracts'
import { crmKeys } from './crmKeys'

// The lead intakes of the company (settings/apps/crm). Reading needs `crm.settings.read`, writing `crm.settings.manage`.
// A write puts the server's answer in both the list and the record cache; an intake is never deleted, only switched off.

function useIntakeAccess(enabled: MaybeRefOrGetter<boolean>) {
  const { can } = useAccess()
  const { me } = useMe()
  return computed(() => toValue(enabled) && !!me.value && can('crm.settings.read'))
}

export function useCrmIntakes(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: crmKeys.intakes,
    enabled: useIntakeAccess(enabled),
    queryFn: () => $api('/api/v1/crm/intakes', { query: { active: 'all' }, schema: CrmIntakeListSchema }),
  })
}

export function useCrmIntake(id: MaybeRefOrGetter<number | null>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const access = useIntakeAccess(enabled)
  return useQuery({
    queryKey: computed(() => crmKeys.intake(toValue(id) ?? 0)),
    enabled: computed(() => access.value && toValue(id) !== null),
    queryFn: () => $api(`/api/v1/crm/intakes/${toValue(id)}`, { schema: CrmIntakeSchema }),
  })
}

function useStoreIntake() {
  const qc = useQueryClient()
  return async (intake: CrmIntake) => {
    await qc.cancelQueries({ queryKey: crmKeys.intakes })
    qc.setQueryData(crmKeys.intake(intake.id), intake)
    qc.setQueryData<CrmIntakeList | undefined>(crmKeys.intakes, (list) => {
      if (!list) return list
      const known = list.items.some(item => item.id === intake.id)
      return known
        ? { items: list.items.map(item => (item.id === intake.id ? intake : item)), total: list.total }
        : { items: [...list.items, intake], total: list.total + 1 }
    })
  }
}

export function useCreateCrmIntake() {
  const { $api } = useApi()
  const store = useStoreIntake()
  return useMutation({
    mutationFn: (body: CrmIntakeCreate): Promise<CrmIntake> => $api('/api/v1/crm/intakes', { method: 'POST', body, schema: CrmIntakeSchema }),
    onSuccess: store,
  })
}

/** One PATCH with the revision the draft was made from; a stale revision answers 409 and the caller reloads. */
export function usePatchCrmIntake() {
  const { $api } = useApi()
  const store = useStoreIntake()
  return useMutation({
    mutationFn: ({ id, body }: { id: number; body: CrmIntakePatch }): Promise<CrmIntake> => $api(`/api/v1/crm/intakes/${id}`, { method: 'PATCH', body, schema: CrmIntakeSchema }),
    onSuccess: store,
  })
}
