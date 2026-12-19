import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { statusTag, type PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import { ApiError } from '@/composables/useApi'
import { LOCATIONS_PATH } from './inventoryPaths'
import { useArchiveInventoryLocation, useInventoryLocation } from './useInventory'

/**
 * The state of one location's record page: the loaded location, the heading props of SharedRecordPage, whether this
 * session may edit it (an internal location, with `inventory.stock.manage`) and the archive or restore with its
 * confirmation. A refusal (stock or open moves still in the location) is kept as `error` for InventoryRefusal.
 */
export function useInventoryLocationRecord() {
  const route = useRoute()
  const { t } = useI18n()
  const { can } = useAccess()
  const hydrated = useHydrated()
  const id = computed(() => Number(route.params.id))
  const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
  const query = useInventoryLocation(computed(() => validId.value ? id.value : null))
  const location = computed(() => query.data.value)
  const backTo = computed(() => safeReturnTo(route.query.returnTo, LOCATIONS_PATH, [LOCATIONS_PATH]))
  const loadError = computed(() => query.error.value ?? (validId.value ? null : new ApiError(404, 'not_found', t('errors.generic'))))
  const editable = computed(() => !!location.value && location.value.usage === 'internal' && can('inventory.stock.manage'))
  const tags = computed<PageHeaderTag[]>(() => {
    const record = location.value
    if (!record) return []
    return [
      statusTag({ tone: record.active ? 'success' : 'neutral', label: t(record.active ? 'inventory.locations.active' : 'inventory.locations.archived') }, 'inventory-location-state'),
      { label: t(`inventory.usages.${record.usage}`), kind: 'category', icon: 'i-lucide-map-pin', testId: 'inventory-location-usage' },
    ]
  })

  const confirming = ref(false)
  const error = ref<unknown>(null)
  const mutation = useArchiveInventoryLocation()
  const busy = computed(() => mutation.isPending.value)
  async function toggleArchive() {
    if (!hydrated.value || busy.value || !location.value) return
    error.value = null
    try {
      await mutation.mutateAsync({ id: location.value.id, archive: location.value.active })
      confirming.value = false
    } catch (cause) {
      error.value = cause
      confirming.value = false
    }
  }
  function saved() { void navigateTo(backTo.value) }

  return reactive({
    header: reactive({
      keepContent: computed(() => !!location.value),
      title: computed(() => location.value?.name ?? t('inventory.locations.record')),
      tags, backTo, loading: query.isLoading, error: loadError,
    }),
    retry: () => { void query.refetch() },
    location, editable, hydrated, busy, confirming, error, backTo, toggleArchive, saved,
  })
}
