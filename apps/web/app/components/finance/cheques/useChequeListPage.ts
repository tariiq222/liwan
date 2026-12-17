import { useKpiVisibility } from '@liwan/ui/app/composables/useKpiVisibility'
import { useFinanceChequeSummary, useFinanceCheques, useSetupChequeJournal } from '@/composables/finance/useFinanceCheques'
import { financeErrorMessage } from '../financeErrors'
import { financeErrorKey } from '../invoices/invoiceErrors'
import { useListFilterQuery, useListLocation } from '../invoices/listLocation'
import { CHEQUES_PATH, chequeFiltersFromQuery, chequeKpiTiles, chequeListParams, chequeSetupProblems, chequeSummaryParams } from './chequeModel'

/**
 * The cheques list page: its heading (title, the result count as a tag and the create link, which carries the list's
 * filters as its returnTo), the KPI strip of its `#kpis` slot and the setup readiness banner. The page owns the
 * SharedListPage shell and ChequeList draws the card in it; `background` is the list behind the create panel, so its
 * header, KPI strip and setup banner are left out.
 */
export function useChequeListPage(background = false) {
  const { t } = useI18n()
  const { can } = useAccess()
  const hydrated = useHydrated()
  const { shown } = useKpiVisibility()
  const filterQuery = useListFilterQuery(CHEQUES_PATH, background)
  const filters = computed(() => chequeFiltersFromQuery(filterQuery.value))
  const allowed = computed(() => can('finance.payments.read'))
  const query = useFinanceCheques(() => chequeListParams(filters.value), allowed)
  // The summary also feeds the setup banner, so it is read whenever the list is open on its own page.
  const summary = useFinanceChequeSummary(() => chequeSummaryParams(filters.value), () => allowed.value && !background)
  const location = useListLocation(CHEQUES_PATH, background)
  const total = computed(() => query.data.value?.total ?? 0)
  const tags = computed(() => query.data.value ? [{ label: t('financeDocuments.countTag', { count: total.value }, total.value), kind: 'count' as const }] : [])
  const createTo = computed(() => can('finance.payments.manage') ? { path: `${CHEQUES_PATH}/new`, query: { returnTo: location.value } } : undefined)

  const setupJournal = useSetupChequeJournal()
  const setupError = ref('')
  const setupProblems = computed(() => (background ? [] : chequeSetupProblems(summary.data.value?.setup)))
  async function fixSetup() {
    if (!hydrated.value || setupJournal.isPending.value || summary.data.value?.setup.incoming_ready !== false) return
    setupError.value = ''
    try {
      await setupJournal.mutateAsync()
    } catch (cause) {
      setupError.value = financeErrorMessage(cause, financeErrorKey, t)
    }
  }

  return reactive({
    header: {
      title: t('financeCheques.title'),
      tags,
      createTo,
      createLabel: t('financeCheques.new'),
      createTestId: 'finance-cheque-new',
      hideHeader: background,
    },
    allowed,
    kpis: {
      shown: computed(() => hydrated.value && shown.value && !background),
      label: t('financeCheques.kpi.label'),
      tiles: computed(() => chequeKpiTiles(filters.value, summary.data.value, t)),
      loading: computed(() => summary.isPending.value),
      error: computed(() => summary.isError.value),
    },
    setup: {
      loading: computed(() => summary.isPending.value),
      problems: setupProblems,
      canFix: computed(() => summary.data.value?.setup.incoming_ready === false && can('finance.journals.manage') && can('finance.accounts.manage')),
      canOpenJournals: computed(() => can('finance.journals.read')),
      busy: computed(() => setupJournal.isPending.value),
      error: computed(() => setupError.value),
      fix: fixSetup,
    },
  })
}

export type ChequeListPageState = ReturnType<typeof useChequeListPage>
