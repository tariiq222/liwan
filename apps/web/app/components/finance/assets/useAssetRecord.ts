import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { statusTag, type PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import { ApiError } from '@/composables/useApi'
import { useDeleteFinanceAsset, useFinanceAsset, useResetFinanceAssetToDraft, useReverseFinanceAssetLine, useValidateFinanceAsset } from '@/composables/finance/useFinanceAssets'
import { recordChildTo } from '@/utils/recordListOrigin'
import { financeErrorMessage } from '../financeErrors'
import { offeredMenuItems, readFinanceActions } from '../financeActions'
import { assetErrorKey } from './assetErrors'
import { ASSETS_PATH, assetCorrectPath } from './assetPaths'
import { ASSET_STATE_TONE } from './assetTones'

/**
 * The state of one asset's record page: the loaded record, the heading props of SharedRecordPage (state and profile
 * tags, back link), the actions the server allows, the edit mode and the one confirmation open at a time. The page owns
 * the SharedRecordPage shell; AssetRecordActions, AssetRecordBody and AssetRecordAside draw its slots from this. Every
 * change waits for the server's answer; a refusal is shown inline in the caller's language.
 */
export type AssetConfirmation = 'validate' | 'delete' | 'resetToDraft' | 'reverseLine'

export function useAssetRecord() {
  const route = useRoute()
  const { t } = useI18n()
  const hydrated = useHydrated()

  const id = computed(() => Number(route.params.id))
  const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
  const query = useFinanceAsset(computed(() => validId.value ? id.value : null))
  const asset = computed(() => query.data.value)
  const backTo = computed(() => safeReturnTo(route.query.returnTo, ASSETS_PATH, [ASSETS_PATH]))
  const correctTo = computed(() => recordChildTo(assetCorrectPath(id.value), route.query, [ASSETS_PATH], route.hash))
  const actions = computed(() => asset.value ? readFinanceActions(asset.value) : null)
  const error = computed(() => query.error.value ?? (validId.value ? null : new ApiError(404, 'not_found', t('errors.generic'))))

  const tags = computed<PageHeaderTag[]>(() => {
    const record = asset.value
    if (!record) return []
    return [
      statusTag({ tone: ASSET_STATE_TONE[record.state], label: t(`financeAssets.states.${record.state}`) }, 'finance-asset-state'),
      { label: record.profile.name, kind: 'category', icon: 'i-lucide-layers', testId: 'finance-asset-profile' },
    ]
  })

  const confirming = ref<AssetConfirmation | null>(null)
  const disposing = ref(false)
  const editing = ref(false)
  // A draft run elsewhere while it is open here leaves edit mode, so the running asset's actions come back.
  watch(() => actions.value?.can('edit'), canEdit => { if (!canEdit) editing.value = false })
  const actionError = ref('')
  const validation = useValidateFinanceAsset()
  const removal = useDeleteFinanceAsset()
  const reset = useResetFinanceAssetToDraft()
  const reversal = useReverseFinanceAssetLine()
  const reverseLine = ref<{ id: number; date: string } | null>(null)
  const reverseDate = ref<string | null>(null)
  const reverseReason = ref('')
  const reverseDateError = ref('')
  const busy = computed(() => validation.isPending.value || removal.isPending.value || reset.isPending.value || reversal.isPending.value)

  function ask(kind: AssetConfirmation) {
    actionError.value = ''
    confirming.value = kind
  }

  async function attempt(work: () => Promise<unknown>) {
    if (!hydrated.value || busy.value) return false
    actionError.value = ''
    reverseDateError.value = ''
    try {
      await work()
      confirming.value = null
      return true
    } catch (cause) {
      const message = financeErrorMessage(cause, assetErrorKey, t)
      if (confirming.value === 'reverseLine' && cause instanceof ApiError && cause.field === 'date') reverseDateError.value = message
      else actionError.value = message
      return false
    }
  }
  const applyValidation = () => attempt(() => validation.mutateAsync(id.value))
  const applyReset = () => attempt(() => reset.mutateAsync(id.value))
  async function applyDelete() {
    if (await attempt(() => removal.mutateAsync(id.value))) await navigateTo(backTo.value, { replace: true })
  }

  function askReverse(line: { id: number; date: string }) {
    reverseLine.value = line
    reverseDate.value = null
    reverseReason.value = ''
    reverseDateError.value = ''
    ask('reverseLine')
  }

  async function applyReverse() {
    if (!reverseLine.value) return
    const date = reverseDate.value
    const reason = reverseReason.value.trim()
    await attempt(() => reversal.mutateAsync({
      id: id.value,
      lineId: reverseLine.value!.id,
      body: { ...(date ? { date } : {}), ...(reason ? { reason } : {}) },
    }))
  }

  watch(reverseDate, () => { reverseDateError.value = '' })

  function edit() {
    confirming.value = null
    actionError.value = ''
    editing.value = true
  }
  const menu = computed(() => {
    const set = actions.value
    if (!set) return []
    return offeredMenuItems(set, [
      ['reset_to_draft', { label: t('financeAssets.actions.resetToDraft'), icon: 'i-lucide-undo-2', onSelect: () => ask('resetToDraft') }],
      ['delete', { label: t('financeAssets.actions.delete'), icon: 'i-lucide-trash-2', destructive: true, onSelect: () => ask('delete') }],
    ])
  })

  return reactive({
    // SharedRecordPage heading props: `v-bind="record.header"`.
    header: reactive({
      keepContent: computed(() => !!asset.value),
      title: computed(() => asset.value?.name ?? t('financeAssets.assets.record')),
      tags,
      backTo,
      loading: query.isLoading,
      error,
    }),
    retry: () => { void query.refetch() },
    asset,
    actions,
    menu,
    busy,
    hydrated,
    backTo,
    correctTo,
    confirming,
    disposing,
    editing,
    edit,
    actionError,
    ask,
    askReverse,
    applyValidation,
    applyDelete,
    applyReset,
    applyReverse,
    reverseLine,
    reverseDate,
    reverseReason,
    reverseDateError,
  })
}

export type AssetRecordState = ReturnType<typeof useAssetRecord>
