import { computed, ref, toValue, watch, type MaybeRefOrGetter } from 'vue'
import { useQuery } from '@tanstack/vue-query'
import { PersonRefSchema } from '@liwan/contracts'

type OwnerName = { id: number; name: string }
const PeopleSchema = PersonRefSchema.array()

/** Resolve only the directory filter's selected user, under the ordinary people-search visibility. */
export function useCustomerOwnerName(id: MaybeRefOrGetter<number | null>, known: MaybeRefOrGetter<OwnerName[]>, enabled: MaybeRefOrGetter<boolean>) {
  const { $api } = useApi()
  const { me } = useMe()
  const context = computed(() => [me.value?.id, me.value?.company.id, me.value?.access_policy_version, me.value?.capabilities, me.value?.platform?.policy_revision])
  // Each navigation/context change rechecks visibility, even if its old query has not been garbage collected yet.
  const lookupScope = computed(() => JSON.stringify([...context.value, toValue(id)]))
  const generation = ref(0)
  watch(lookupScope, () => { generation.value++ }, { flush: 'sync' })
  const row = computed(() => toValue(known).find(person => person.id === toValue(id)))
  const query = useQuery({
    queryKey: computed(() => ['customers', 'owner-name', ...context.value, toValue(id), generation.value]),
    enabled: computed(() => !!me.value && toValue(enabled) && toValue(id) !== null && !row.value),
    // Revisiting a selection rechecks visibility; a previous selection never supplies a placeholder name.
    gcTime: 0,
    queryFn: ({ signal }) => $api('/api/v1/people', { query: { user_id: toValue(id) }, schema: PeopleSchema, signal }),
  })
  const resolved = computed(() => !query.error.value
    ? query.data.value?.find(person => person.user_id === toValue(id))
    : undefined)
  const owners = computed(() => row.value || !toValue(enabled)
    ? toValue(known)
    : [...toValue(known), ...(resolved.value ? [{ id: resolved.value.user_id, name: resolved.value.name }] : [])])
  // The shared picker remembers names for editing records. This filter must forget names it can no longer resolve.
  const forgotten = ref(0)
  watch(() => row.value?.name ?? resolved.value?.name, (name, before) => {
    if (name === undefined && before !== undefined) forgotten.value++
  }, { flush: 'sync' })
  const pickerKey = computed(() => JSON.stringify([...context.value, toValue(id), forgotten.value]))
  return { owners, pickerKey }
}
