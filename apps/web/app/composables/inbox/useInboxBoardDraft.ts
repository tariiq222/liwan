import { computed, ref, watch } from 'vue'

/**
 * The draft of a board panel over one stored answer. It starts again from each new answer unless it holds an edit, and
 * tells the board at once whether it holds one.
 */
export function useInboxBoardDraft<S, D>(stored: () => S | undefined, toDraft: (value: S) => D, readonly: () => boolean, onDirty: (dirty: boolean) => void) {
  const draft = ref<D | null>(null)
  const initial = ref('')
  const dirty = computed(() => !readonly() && draft.value !== null && JSON.stringify(draft.value) !== initial.value)
  function reset(value = stored()) {
    if (value === undefined) return
    draft.value = toDraft(value)
    initial.value = JSON.stringify(draft.value)
  }
  watch(stored, () => { if (!dirty.value) reset() }, { immediate: true })
  watch(dirty, onDirty, { flush: 'sync' })
  return { draft, dirty, reset }
}
