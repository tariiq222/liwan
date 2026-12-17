import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { statusTag, type PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import { ApiError } from '@/composables/useApi'
import { useFinanceCurrencies } from '@/composables/finance/useFinanceCurrency'
import { CURRENCIES_PATH, routeCurrencyCode } from './currencyModel'

/**
 * The state of one currency's record page: the currency (read from the full list, the API has no single read), the
 * company currency the rates are expressed in, and the heading props of SharedRecordPage with the way back to the list.
 * `background` is the record behind a rate's create panel: its own way back comes from the panel's returnTo.
 */
export function useCurrencyRecord(background = false) {
  const route = useRoute()
  const { t } = useI18n()
  const { can } = useAccess()
  const allowed = computed(() => can('finance.currency.read'))
  const code = computed(() => routeCurrencyCode(route.params.code))
  const query = useFinanceCurrencies(null, allowed)
  const currency = computed(() => query.data.value?.items.find(item => item.code === code.value) ?? null)
  const companyCurrency = computed(() => query.data.value?.items.find(item => item.is_company_currency)?.code ?? '')
  const backTo = computed(() => background ? CURRENCIES_PATH : safeReturnTo(route.query.returnTo, CURRENCIES_PATH, [CURRENCIES_PATH]))
  const missing = computed(() => !code.value || (!!query.data.value && !currency.value))
  const error = computed(() => query.error.value ?? (missing.value ? new ApiError(404, 'not_found', t('errors.generic')) : null))

  const tags = computed<PageHeaderTag[]>(() => {
    const record = currency.value
    if (!record) return []
    return [
      statusTag({ tone: record.active ? 'success' : 'neutral', label: t(`financeCurrency.states.${record.active ? 'active' : 'inactive'}`) }, 'finance-currency-state'),
      ...(record.is_company_currency ? [{ label: t('financeCurrency.companyCurrency'), kind: 'category' as const, icon: 'i-lucide-building-2' as const, testId: 'finance-currency-company' }] : []),
    ]
  })

  return reactive({
    header: reactive({
      keepContent: computed(() => !!currency.value),
      title: computed(() => currency.value ? `${currency.value.code} · ${currency.value.name}` : t('financeCurrency.recordKind')),
      tags,
      backTo,
      backLabel: t('financeCurrency.title'),
      loading: query.isLoading,
      error: computed(() => allowed.value ? error.value : new ApiError(403, 'forbidden', t('financeCurrency.forbidden'))),
    }),
    retry: () => { void query.refetch() },
    code,
    currency,
    companyCurrency,
    deactivating: ref(false),
    // The refusal of the last activation change, shown above the rates.
    message: ref(''),
  })
}

export type CurrencyRecordState = ReturnType<typeof useCurrencyRecord>
