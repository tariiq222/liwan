import type { Ref } from 'vue'
import { keepPreviousData, useQuery } from '@tanstack/vue-query'
import { PersonRefSchema } from '@liwan/contracts'

const PersonListSchema = PersonRefSchema.array()

export const PEOPLE_ENDPOINT = '/api/v1/people'

/** The cache key and request query of one person search; two endpoints, or a search for deciders, never share cached results. */
export function peopleSearch(endpoint: string, q: string, deciders = false) {
  return { key: ['people', endpoint, q, ...(deciders ? ['deciders'] : [])], query: { q: q || undefined, limit: 50, deciders: deciders ? 1 : undefined } }
}

// `endpoint` is another route answering the same person list (for example the people one application accepts for a role).
// `deciders` leaves out the vendor support account, for the choice of an approver, a reviewer, a sponsor or someone who does the
// customer's work (an opportunity agent, a ticket assignee, a phone's user).
export function usePeople(q: Ref<string>, enabled: Ref<boolean> = ref(true), endpoint: Ref<string> = ref(PEOPLE_ENDPOINT), deciders: Ref<boolean> = ref(false)) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => peopleSearch(endpoint.value, q.value, deciders.value).key),
    placeholderData: keepPreviousData,
    // No minimum-length gate: an empty query still returns a usable "everyone"
    // list. Callers that pick from a fixed list pass `enabled: false`.
    enabled,
    queryFn: () => $api(endpoint.value, { query: peopleSearch(endpoint.value, q.value, deciders.value).query, schema: PersonListSchema }),
  })
}
