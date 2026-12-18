import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { statusTag, type PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import { ApiError } from '@/composables/useApi'
import { PICKING_STATE_TONE } from './inventoryFormat'
import { doneValid, initialDone, shortLineCount, validateBody, type DoneQuantities } from './inventoryPickingDraft'
import { PICKINGS_PATH } from './inventoryPaths'
import { useInventoryPicking, useInventoryPickingAction, type PickingAction } from './useInventory'

/**
 * The state of one picking's record page: the loaded picking, the heading props of SharedRecordPage, the actions the
 * server allows (`actions`: the page shows exactly these) and the one confirmation open at a time (cancel, validate with
 * its done quantities). Every transition waits for the server's answer; a refusal (a negative-stock list, a state that
 * moved) is kept as `error` for InventoryRefusal.
 */
export type PickingConfirmation = 'cancel' | 'validate'

export function useInventoryPickingRecord() {
  const route = useRoute()
  const { t } = useI18n()
  const hydrated = useHydrated()
  const id = computed(() => Number(route.params.id))
  const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
  const query = useInventoryPicking(computed(() => validId.value ? id.value : null))
  const picking = computed(() => query.data.value)
  const backTo = computed(() => safeReturnTo(route.query.returnTo, PICKINGS_PATH, [PICKINGS_PATH]))
  const loadError = computed(() => query.error.value ?? (validId.value ? null : new ApiError(404, 'not_found', t('errors.generic'))))

  const tags = computed<PageHeaderTag[]>(() => {
    const record = picking.value
    if (!record) return []
    return [
      statusTag({ tone: PICKING_STATE_TONE[record.state], label: t(`inventory.pickingStates.${record.state}`) }, 'inventory-picking-state'),
      { label: t(`inventory.pickingKinds.${record.kind}`), kind: 'category', icon: 'i-lucide-truck', testId: 'inventory-picking-kind' },
    ]
  })

  const confirming = ref<PickingConfirmation | null>(null)
  const done = ref<DoneQuantities>({})
  const error = ref<unknown>(null)
  const mutation = useInventoryPickingAction()
  const busy = computed(() => mutation.isPending.value)
  const lines = computed(() => picking.value?.lines ?? [])
  const canValidate = computed(() => doneValid(lines.value, done.value))
  const shortLines = computed(() => shortLineCount(lines.value, done.value))

  async function run(action: PickingAction, body?: ReturnType<typeof validateBody>) {
    if (!hydrated.value || busy.value || !picking.value) return false
    error.value = null
    try {
      await mutation.mutateAsync({ id: picking.value.id, action, body })
      confirming.value = null
      return true
    } catch (cause) {
      error.value = cause
      return false
    }
  }
  const confirmPicking = () => run('confirm')
  const reserve = () => run('reserve')
  const cancel = () => run('cancel')
  async function validate() {
    if (!picking.value || !canValidate.value) return false
    return run('validate', validateBody(picking.value.lines, done.value))
  }
  function ask(kind: PickingConfirmation) {
    error.value = null
    if (kind === 'validate' && picking.value) done.value = initialDone(picking.value.lines)
    confirming.value = kind
  }
  // A state that moved elsewhere closes an open confirmation the picking no longer offers.
  watch(() => picking.value?.actions, (actions) => {
    if (confirming.value === 'cancel' && !actions?.cancel) confirming.value = null
    if (confirming.value === 'validate' && !actions?.validate) confirming.value = null
  })

  return reactive({
    header: reactive({
      keepContent: computed(() => !!picking.value),
      title: computed(() => picking.value?.name ?? t('inventory.pickings.record')),
      tags,
      backTo,
      loading: query.isLoading,
      error: loadError,
    }),
    retry: () => { void query.refetch() },
    picking, hydrated, busy, confirming, done, error, canValidate, shortLines, lines,
    ask, confirmPicking, reserve, cancel, validate,
  })
}

export type InventoryPickingRecordState = ReturnType<typeof useInventoryPickingRecord>
