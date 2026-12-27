import { computed, ref, toValue, watch, type MaybeRefOrGetter } from 'vue'
import { refDebounced } from '@vueuse/core'
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/vue-query'
import { ProjectDetailSchema, type ProjectRefSchema } from '@liwan/contracts'
import type { z } from 'zod'
import { projectKeys } from './projectKeys'
import { ApiError } from './useApi'
import { fetchProjectOptions, PROJECT_OPTIONS_PAGE } from '../modules/pmo/projectOptions'

type ProjectRef = z.infer<typeof ProjectRefSchema>

/** Task filters browse small pages only when opened; a linked selection resolves independently. */
export function useTaskProjectChoices(available: MaybeRefOrGetter<boolean>, open: MaybeRefOrGetter<boolean>, selectedId: MaybeRefOrGetter<number | undefined>) {
  const { $api } = useApi()
  const client = useQueryClient()
  const search = ref('')
  const debounced = refDebounced(search, () => search.value.trim() ? 250 : 0)
  const term = computed(() => debounced.value.trim())
  const allowed = computed(() => toValue(available))
  const active = computed(() => allowed.value && toValue(open))
  const recheckSelection = ref(false)
  let selectionReadsAtOpen = 0
  function selectionReadCount() {
    const state = client.getQueryState(projectKeys.detail(toValue(selectedId) ?? 0))
    return (state?.dataUpdateCount ?? 0) + (state?.errorUpdateCount ?? 0)
  }
  const suggestions = useInfiniteQuery({
    queryKey: computed(() => [...projectKeys.minimal, 'task-filter', term.value] as const),
    enabled: active,
    queryFn: async ({ queryKey, pageParam, signal }) => {
      const page = await fetchProjectOptions($api, queryKey[3], pageParam, signal)
      // Authority belongs to this response's rows, not the infinite query's latest update.
      return { ...page, readAt: Date.now(), denials: Object.fromEntries(page.items.map(project =>
        [project.id, client.getQueryState(projectKeys.detail(project.id))?.errorUpdateCount ?? 0])) }
    },
    initialPageParam: 0,
    getNextPageParam: (last, pages) => last.hasMore ? pages.length * PROJECT_OPTIONS_PAGE : undefined,
    staleTime: 5 * 60 * 1000,
  })
  watch(active, async (value) => {
    if (value) {
      selectionReadsAtOpen = selectionReadCount()
      recheckSelection.value = true
      return
    }
    recheckSelection.value = false
    search.value = ''
    const filters = { queryKey: [...projectKeys.minimal, 'task-filter'] }
    await client.cancelQueries(filters)
    if (!active.value) await client.resetQueries(filters)
  }, { flush: 'post' })
  const pendingSearch = computed(() => search.value.trim() !== term.value)
  const projects = computed(() => allowed.value && !pendingSearch.value ? suggestions.data.value?.pages.flatMap(page => page.items) ?? [] : [])
  const known = ref<{ project: ProjectRef; updatedAt: number; denials: number }>()
  const id = computed(() => {
    const value = toValue(selectedId)
    return allowed.value && value && Number.isInteger(value) && value > 0 ? value : undefined
  })
  const selectedQuery = useQuery({
    queryKey: computed(() => projectKeys.detail(id.value ?? 0)),
    enabled: computed(() => !!id.value && known.value?.project.id !== id.value && !projects.value.some(project => project.id === id.value)),
    queryFn: ({ queryKey, signal }) => $api(`/api/v1/projects/${queryKey[2]}`, { signal, schema: ProjectDetailSchema }),
    select: detail => ({ id: detail.id, name: detail.name }),
    staleTime: 5 * 60 * 1000,
  })
  // Validate an off-page selection once per opening, even while the detail cache is fresh.
  // Search changes and a native search reset after choosing a suggestion do not repeat the read.
  watch([active, suggestions.isSuccess, suggestions.isFetching, suggestions.dataUpdatedAt, pendingSearch], () => {
    if (!active.value || !recheckSelection.value || !suggestions.isSuccess.value || suggestions.isFetching.value || pendingSearch.value) return
    recheckSelection.value = false
    if (id.value && !projects.value.some(project => project.id === id.value) && !selectedQuery.isFetching.value
      && selectionReadCount() === selectionReadsAtOpen) {
      void selectedQuery.refetch()
    }
  }, { flush: 'post' })
  function rememberAuthority(project: ProjectRef, updatedAt: number) {
    return { project, updatedAt, denials: client.getQueryState(projectKeys.detail(project.id))?.errorUpdateCount ?? 0 }
  }
  function choiceAuthority(value: number | undefined) {
    if (!allowed.value || pendingSearch.value) return undefined
    const pages = suggestions.data.value?.pages ?? []
    for (let index = pages.length - 1; index >= 0; index--) {
      const page = pages[index]!
      const project = page.items.find(item => item.id === value)
      if (project) return { project, updatedAt: page.readAt, denials: page.denials[project.id] ?? 0 }
    }
    return undefined
  }
  watch([id, projects, selectedQuery.data, suggestions.dataUpdatedAt, selectedQuery.dataUpdatedAt], () => {
    let next = known.value?.project.id === id.value ? known.value : undefined
    const detail = selectedQuery.data.value
    if (!selectedQuery.error.value && detail && detail.id === id.value && (!next || selectedQuery.dataUpdatedAt.value >= next.updatedAt)) {
      next = rememberAuthority(detail, selectedQuery.dataUpdatedAt.value)
    }
    const choice = choiceAuthority(id.value)
    if (choice && (!next || choice.updatedAt >= next.updatedAt)) next = choice
    known.value = next
  }, { immediate: true, flush: 'sync' })
  const selectionError = computed(() => {
    const error = selectedQuery.error.value
    const authority = known.value?.project.id === id.value ? known.value : undefined
    const denials = client.getQueryState(projectKeys.detail(id.value ?? 0))?.errorUpdateCount ?? 0
    return error && (!authority || denials > authority.denials || selectedQuery.errorUpdatedAt.value > authority.updatedAt) ? error : null
  })
  const hidden = computed(() => selectionError.value instanceof ApiError && [403, 404].includes(selectionError.value.status))
  const selected = computed(() => allowed.value && !hidden.value && known.value && known.value.project.id === id.value ? known.value.project : undefined)
  const items = computed(() => {
    const choices = hidden.value ? projects.value.filter(project => project.id !== id.value) : projects.value
    return selected.value && !choices.some(project => project.id === selected.value?.id) ? [selected.value, ...choices] : choices
  })
  function remember(value: number | undefined) {
    recheckSelection.value = false
    known.value = choiceAuthority(value)
  }
  return { search, suggestions, selectedQuery, selectionError, selected, items, pendingSearch, remember }
}
