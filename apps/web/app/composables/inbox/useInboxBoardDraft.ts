import { computed, ref, watch } from 'vue'
import { useSsrQuerySeed } from '../../lib/vueQuerySsr'

/**
 * The draft of a board panel over one stored answer. It starts again from each new answer unless it holds an edit, and
 * tells the board at once whether it holds one. A panel of several drafts tells it for all of them itself.
 */
export function useInboxBoardDraft<S, D>(stored: () => S | undefined, toDraft: (value: S) => D, readonly: () => boolean, onDirty?: (dirty: boolean) => void) {
  const draft = ref<D | null>(null)
  const initial = ref('')
  const dirty = computed(() => !readonly() && draft.value !== null && JSON.stringify(draft.value) !== initial.value)
  function reset(value = stored()) {
    if (value === undefined) return
    draft.value = toDraft(value)
    initial.value = JSON.stringify(draft.value)
  }
  /** The fields that were edited, so that a save leaves the others to whoever changed them meanwhile. */
  function changes(): Partial<D> {
    const before = JSON.parse(initial.value) as Record<string, unknown>
    return Object.fromEntries(Object.entries(draft.value as object).filter(([field, value]) => JSON.stringify(value) !== JSON.stringify(before[field]))) as Partial<D>
  }
  watch(stored, () => { if (!dirty.value) reset() }, { immediate: true })
  // The watcher does not run again on the server, and the first draw in the browser has the answer already.
  useSsrQuerySeed({ data: computed(stored) }, reset)
  if (onDirty) watch(dirty, onDirty, { flush: 'sync' })
  return { draft, dirty, reset, changes }
}

/**
 * What the answer to a panel's Save and its Cancel do with the draft: it starts again from what was saved, which the
 * reader is told, or from what is stored, and Cancel closes the panel. `errorKey` names a refusal that has its own words.
 */
export function useInboxBoardSettle<S>(
  reset: (value?: S) => void,
  close: () => void,
  { savedKey = 'inbox.settings.saved', errorKey }: { savedKey?: string; errorKey?: (error: unknown) => string | null | undefined } = {},
) {
  const { t } = useI18n()
  const toast = useToast()
  return {
    answer: {
      onSuccess: (saved: S) => {
        reset(saved)
        toast.add({ title: t(savedKey), color: 'success' })
      },
      onError: (error: unknown) => {
        const key = errorKey?.(error)
        toast.add({ title: key ? t(key) : error instanceof Error ? error.message : t('errors.generic'), color: 'error' })
      },
    },
    cancel: () => {
      reset()
      close()
    },
  }
}

/**
 * One Save that needs several requests. They run in order and stop at the first refusal: the ones before it stay saved,
 * and `failure` says whether there were any. Each request settles its own part of the draft.
 */
export function boardRequests() {
  const saving = ref(false)
  const failure = ref<{ partly: boolean; error: unknown } | null>(null)
  async function send(requests: readonly (() => Promise<void>)[]): Promise<boolean> {
    failure.value = null
    saving.value = true
    let saved = 0
    try {
      for (const request of requests) {
        await request()
        saved += 1
      }
      return true
    } catch (error) {
      failure.value = { partly: saved > 0, error }
      return false
    } finally {
      saving.value = false
    }
  }
  return { saving, failure, send }
}
