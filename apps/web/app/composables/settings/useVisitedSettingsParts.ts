import { shallowRef, toValue, watch, type MaybeRefOrGetter } from 'vue'

/** Page-local reads start on first visit; mounted editors retain drafts and invalidation while hidden. */
export function useVisitedSettingsParts(parts: MaybeRefOrGetter<readonly { id: string }[]>, inTab: (partId: string) => boolean) {
  const visited = shallowRef<ReadonlySet<string>>(new Set())
  watch(() => toValue(parts).map(part => ({ id: part.id, active: inTab(part.id) })), (visible) => {
    visited.value = new Set(visible.filter(part => part.active || visited.value.has(part.id)).map(part => part.id))
  }, { immediate: true, flush: 'sync' })
  return (partId: string) => toValue(parts).some(part => part.id === partId) && visited.value.has(partId)
}
