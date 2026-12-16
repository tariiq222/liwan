<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import { ApiError } from '@/composables/useApi'
import { useFinanceFxPreview, usePostFxRevaluation } from '@/composables/finance/useFinanceFxRevaluations'
import { financeToday } from '@/composables/finance/financeFiscalSetup'
import { queryDay } from '@/utils/routeQuery'
import FxRevaluationLines from './FxRevaluationLines.vue'
import FxRevaluationSummary from './FxRevaluationSummary.vue'
import { blockerMessage, currencyErrorMessage, currencyPath, FISCAL_SETUP_TO, FX_PAGE_SIZE, previousMonthEnd } from './currencyModel'

// The create panel of a revaluation: choose the day (in the URL, so a refresh shows the same preview), read what the run
// would post, then post exactly that preview: the post repeats the preview's digest, and when the inputs changed meanwhile
// the server refuses (409) and the preview is read again for review. The server's blockers disable the post.
defineProps<{ backTo: RouteLocationRaw }>()
const emit = defineEmits<{ saved: [id: number] }>()
const { t } = useI18n()
const { can } = useAccess()
const route = useRoute()
const router = useRouter()
const hydrated = useHydrated()
const today = financeToday()
const date = computed(() => queryDay(route.query.date) ?? previousMonthEnd())
const page = ref(1)
watch(date, () => { page.value = 1 })
const preview = useFinanceFxPreview(date, () => ({ limit: FX_PAGE_SIZE, offset: (page.value - 1) * FX_PAGE_SIZE }))
const post = usePostFxRevaluation()
const failure = ref('')
const canPost = computed(() => can('finance.currency.manage') && can('finance.entries.post'))
const data = computed(() => preview.data.value)
const current = computed(() => !!data.value && data.value.date === date.value && !preview.isPlaceholderData.value)
const blocked = computed(() => !data.value || data.value.blockers.length > 0)

function setDate(value: string | null) {
  failure.value = ''
  void router.replace({ path: route.path, query: { ...route.query, date: value ?? undefined } })
}

/** Where a blocker is fixed: the currency without a rate, or the fiscal setup's exchange accounts. */
function blockerLink(code: string, currencies: string[] | undefined) {
  if (code === 'missing_exchange_rate' && currencies?.length === 1) return { to: currencyPath(currencies[0]!), label: t('financeCurrency.fx.fixRate') }
  if (code === 'exchange_config_missing') return { to: FISCAL_SETUP_TO, label: t('financeCurrency.fx.fixConfig') }
  return null
}
const blockerRows = computed(() => (data.value?.blockers ?? []).map(blocker => ({
  code: blocker.code, text: blockerMessage(blocker, t), link: blockerLink(blocker.code, blocker.details.currencies),
})))

async function submit() {
  const shown = data.value
  if (!hydrated.value || post.isPending.value || !shown || !current.value || blocked.value || !canPost.value) return
  failure.value = ''
  try {
    const run = await post.mutateAsync({ date: shown.date, basis_digest: shown.basis_digest })
    emit('saved', run.id)
  } catch (cause) {
    failure.value = currencyErrorMessage(cause, t)
    if (cause instanceof ApiError && cause.code === 'fx_revaluation_changed') await preview.refetch()
  }
}
</script>

<template>
  <UForm novalidate :state="{ date }" class="liwan-form" method="post" data-testid="finance-fx-preview" @submit="submit">
    <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="failure" data-testid="finance-fx-post-error" />
    <SharedFormSection panel :title="t('financeCurrency.fx.form.details')" :description="t('financeCurrency.fx.form.hint')">
      <div class="liwan-auto-grid gap-4">
        <UFormField :label="t('financeCurrency.fx.columns.date')" name="finance-fx-date" required :help="t('financeCurrency.fx.form.dateHint')">
          <SharedDateField id="finance-fx-date" :model-value="date" :max-value="today" :disabled="!hydrated || post.isPending.value" data-testid="finance-fx-date" @update:model-value="setDate" />
        </UFormField>
      </div>
      <dl v-if="data" class="mt-4 grid gap-2 text-sm">
        <div class="flex flex-wrap justify-between gap-2"><dt class="text-muted">{{ t('financeCurrency.fx.columns.method') }}</dt><dd>{{ t(`finance.sections.currency.method.options.${data.method}`) }}</dd></div>
        <div class="flex flex-wrap justify-between gap-2">
          <dt class="text-muted">{{ t('financeCurrency.fx.columns.reversal') }}</dt>
          <dd data-testid="finance-fx-reversal-date">
            <template v-if="data.reversal_date">{{ t('financeCurrency.fx.reversedOn') }} <bdi class="tabular-nums">{{ data.reversal_date }}</bdi></template>
            <template v-else>{{ t('finance.sections.currency.reversal.options.none') }}</template>
          </dd>
        </div>
      </dl>
    </SharedFormSection>

    <SharedPageState :loading="preview.isPending.value" :error="preview.error.value" :keep-content="!!data" @retry="preview.refetch">
      <div v-if="data" class="grid gap-(--liwan-gap-card)">
        <UAlert v-if="data.blockers.length" role="alert" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="t('financeCurrency.fx.blockedTitle')" data-testid="finance-fx-blockers">
          <template #description>
            <ul class="grid gap-1">
              <li v-for="row in blockerRows" :key="row.code" :data-testid="`finance-fx-blocker-${row.code}`">
                {{ row.text }}
                <NuxtLink v-if="row.link" :to="row.link.to" class="ms-1 underline">{{ row.link.label }}</NuxtLink>
              </li>
            </ul>
          </template>
        </UAlert>
        <FxRevaluationSummary :totals="data.totals" :by-currency="data.by_currency" :rates="data.rates" />
        <FxRevaluationLines :lines="data.lines" :page="page" :loading="preview.isFetching.value" :disabled="!hydrated" @update:page="value => { page = value }" />
      </div>
    </SharedPageState>

    <SharedFormActions>
      <span v-if="!canPost" class="text-xs text-muted" data-testid="finance-fx-post-forbidden">{{ t('financeCurrency.fx.form.postForbidden') }}</span>
      <span v-else class="text-xs text-muted">{{ t('financeCurrency.fx.form.postHint') }}</span>
      <div class="ms-auto flex flex-wrap items-center gap-2">
        <UButton type="button" color="neutral" variant="outline" :to="backTo" :label="t('app.cancel')" />
        <UButton type="submit" color="primary" :disabled="!hydrated || post.isPending.value || !current || blocked || !canPost" :loading="post.isPending.value" :label="t('financeCurrency.fx.form.post')" data-testid="finance-fx-post" />
      </div>
    </SharedFormActions>
  </UForm>
</template>
