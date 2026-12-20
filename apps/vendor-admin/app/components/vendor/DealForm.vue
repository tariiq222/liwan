<script setup lang="ts">
import { AGREEMENT_MAX_TRIAL_DAYS, riyadhDate, type AgreementTerms, type CatalogRelease, type GuidePriceList } from '@liwan/commercial-contracts'
import { formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'
import { guideOf, type ChangeBase, type DealDraft, type DealFormField } from '@/utils/vendorAgreements'
import { appName, parseCount, sar } from '@/utils/vendorCommercial'
import { sellableApps } from '@/utils/vendorEntitlement'
import { formatBusinessDate } from '@/utils/vendorTime'
/*
 * What is sold, in the same fields for a first deal, a change and an open draft. `change` says what is being changed: a first deal has no start to
 * choose, and once the trial is over a change has no trial. Its setup fee is its own, billed with the first charge the change causes.
 */
const props = defineProps<{
  release: CatalogRelease | undefined
  /** Null when the guide prices could not be read: nothing is claimed about them then. */
  guidePrices: GuidePriceList | null
  terms: AgreementTerms | null
  errors: Partial<Record<DealFormField, string>>
  submitted: boolean
  disabled: boolean
  change: ChangeBase | null
}>()
const draft = defineModel<DealDraft>({ required: true })
const { t, locale } = useI18n()
// An application of this deal that is no longer on sale stays in the list, so it can be taken out.
const appItems = computed(() => {
  const onSale = sellableApps(props.release)
  const kept = draft.value.apps.filter(id => !onSale.some(app => app.id === id))
  const labelOf = (id: string) => { const app = props.release?.applications.find(a => a.id === id); return app ? appName(app, locale.value) : id }
  return [...onSale.map(app => app.id), ...kept].map(id => ({ value: id, label: labelOf(id) }))
})
const opening = computed(() => !props.change || props.change.in_trial)
const guide = computed(() => (props.terms && props.guidePrices ? guideOf(props.terms, props.guidePrices.items) : null))
const amount = (minor: number) => formatCommercialMoney(sar(minor), locale.value)
const belowFloor = computed(() => (props.terms && guide.value?.floor_minor !== null && guide.value?.floor_minor !== undefined ? props.terms.recurring_minor < guide.value.floor_minor : false))
// Judged on what is typed, so the seller reads it before the draft is saved.
const aboveAiDefault = computed(() => props.guidePrices !== null && (parseCount(draft.value.ai_allowance_units) ?? 0) > props.guidePrices.ai_default_units)
const setupFeeHint = computed(() => t(`vendor.agreements.fields.${opening.value && draft.value.starts === 'now' ? 'setupFeeHint' : draft.value.starts === 'renewal' ? 'setupFeeHintRenewal' : 'setupFeeHintNow'}`))
const unitItems = computed(() => (['month', 'year'] as const).map(value => ({ value, label: t(`vendor.agreements.unit.${value}`) })))
const endItems = computed(() => (['months', 'date'] as const).map(value => ({ value, label: t(`vendor.agreements.endsBy.${value}`) })))
const startItems = computed(() => (['now', 'renewal'] as const).map(value => ({ value, label: t(`vendor.agreements.startsOn.${value}`), testId: `deal-starts-${value}` })))
const money = computed(() => ({ unit: t('vendor.common.sar'), unitLabel: t('vendor.common.sarName') }))
const today = riyadhDate(new Date())
</script>
<template>
  <div class="grid gap-(--liwan-gap-section)" data-slot="deal-form">
    <SharedFormSection panel :title="t('vendor.agreements.sections.apps')" :description="t('vendor.agreements.sections.appsHint')">
      <SharedFormField name="apps" :label="t('vendor.agreements.fields.apps')" required :error="errors.apps" :submitted="submitted">
        <UCheckboxGroup v-model="draft.apps" :items="appItems" value-key="value" variant="card" :disabled="disabled" :ui="{ fieldset: 'grid gap-2 sm:grid-cols-2 lg:grid-cols-3' }" data-testid="deal-apps" />
      </SharedFormField>
    </SharedFormSection>

    <SharedFormSection panel :title="t('vendor.agreements.sections.capacity')">
      <div class="grid gap-4 sm:grid-cols-2">
        <SharedFormField name="users" :label="t('vendor.agreements.fields.users')" required :error="errors.users" :submitted="submitted"><UInput v-model="draft.users" inputmode="numeric" dir="ltr" class="w-full" :disabled="disabled" data-testid="deal-users" /></SharedFormField>
        <SharedFormField name="storage_mb" :label="t('vendor.agreements.fields.storage')" required :error="errors.storage_mb" :submitted="submitted"><UInput v-model="draft.storage_gb" inputmode="numeric" dir="ltr" class="w-full" :disabled="disabled" data-testid="deal-storage" /></SharedFormField>
        <SharedFormField name="extra_branches" :label="t('vendor.agreements.fields.branches')" required :help="t('vendor.agreements.fields.branchesHint')" :error="errors.extra_branches" :submitted="submitted"><UInput v-model="draft.extra_branches" inputmode="numeric" dir="ltr" class="w-full" :disabled="disabled" /></SharedFormField>
        <div class="grid content-start gap-1">
          <SharedFormField name="ai_allowance_units" :label="t('vendor.agreements.fields.ai')" :help="t('vendor.agreements.fields.aiHint')" :error="errors.ai_allowance_units" :submitted="submitted"><UInput v-model="draft.ai_allowance_units" inputmode="numeric" dir="ltr" class="w-full" :disabled="disabled" data-testid="deal-ai" /></SharedFormField>
          <p v-if="guidePrices && aboveAiDefault" class="text-sm font-medium text-warning-800 dark:text-warning" role="status" data-testid="deal-above-ai-default">{{ t('vendor.agreements.aboveAiDefault', { units: guidePrices.ai_default_units }) }}</p>
        </div>
      </div>
    </SharedFormSection>

    <SharedFormSection panel :title="t('vendor.agreements.sections.price')" :description="t('vendor.agreements.sections.priceHint')">
      <div class="grid gap-4">
        <div class="grid gap-4 sm:grid-cols-2">
          <SharedMoneyField v-model="draft.recurring" name="recurring_minor" v-bind="money" :label="t('vendor.agreements.fields.recurring')" required :error="errors.recurring_minor" :submitted="submitted" :disabled="disabled" />
          <SharedMoneyField v-model="draft.setup_fee" name="setup_fee_minor" v-bind="money" :label="t('vendor.agreements.fields.setupFee')" required :help="setupFeeHint" :error="errors.setup_fee_minor" :submitted="submitted" :disabled="disabled" />
        </div>
        <p v-if="!guidePrices" class="text-sm text-muted" data-testid="deal-guide-unreadable">{{ t('vendor.agreements.guideUnreadable') }}</p>
        <dl v-else class="grid gap-3 rounded-control bg-elevated p-3 text-sm sm:grid-cols-2" data-testid="deal-guide">
          <template v-if="guide && guide.guide_minor !== null && guide.floor_minor !== null">
            <div><dt class="text-muted">{{ t('vendor.agreements.guide') }}</dt><dd class="font-semibold tabular-nums"><bdi dir="ltr">{{ amount(guide.guide_minor) }}</bdi></dd></div>
            <div><dt class="text-muted">{{ t('vendor.agreements.floor') }}</dt><dd class="font-semibold tabular-nums"><bdi dir="ltr">{{ amount(guide.floor_minor) }}</bdi></dd></div>
            <div v-if="belowFloor" class="font-medium text-warning-800 sm:col-span-2 dark:text-warning" data-testid="deal-below-floor">{{ t('vendor.agreements.belowFloor') }}</div>
          </template>
          <div v-else class="text-muted sm:col-span-2" data-testid="deal-no-guide">{{ t(guide ? 'vendor.agreements.guideMissing' : 'vendor.agreements.guidePending') }}</div>
        </dl>
        <div class="grid gap-4 sm:grid-cols-2">
          <SharedFormField name="cadence" :label="t('vendor.agreements.fields.cadence')" required :error="errors.cadence" :submitted="submitted">
            <div class="flex items-center gap-2">
              <UInput v-model="draft.cadence_count" inputmode="numeric" dir="ltr" class="w-20" :disabled="disabled" :aria-label="t('vendor.agreements.fields.cadenceCount')" />
              <USelect v-model="draft.cadence_unit" :items="unitItems" value-key="value" class="min-w-0 flex-1" :disabled="disabled" :aria-label="t('vendor.agreements.fields.cadenceUnit')" />
            </div>
          </SharedFormField>
          <div class="grid content-start gap-3">
            <SharedSegmentedControl v-model="draft.ends_by" :items="endItems" :label="t('vendor.agreements.fields.ends')" :disabled="disabled" block />
            <SharedFormField v-if="draft.ends_by === 'months'" name="term_months" :label="t('vendor.agreements.fields.termMonths')" required :error="errors.term_months" :submitted="submitted"><UInput v-model="draft.term_months" inputmode="numeric" dir="ltr" class="w-full" :disabled="disabled" /></SharedFormField>
            <SharedFormField v-else name="end_date" :label="t('vendor.agreements.fields.endDate')" required :error="errors.end_date" :submitted="submitted"><SharedDateField v-model="draft.end_date" :min-value="today" :disabled="disabled" /></SharedFormField>
          </div>
        </div>
      </div>
    </SharedFormSection>

    <SharedFormSection v-if="opening" panel :title="t('vendor.agreements.sections.trial')">
      <SharedFormField name="trial_days" :label="t('vendor.agreements.fields.trialDays')" required :help="t('vendor.agreements.fields.trialDaysHint', { max: AGREEMENT_MAX_TRIAL_DAYS })" :error="errors.trial_days" :submitted="submitted"><UInput v-model="draft.trial_days" inputmode="numeric" dir="ltr" class="w-full sm:w-40" :disabled="disabled" data-testid="deal-trial-days" /></SharedFormField>
    </SharedFormSection>

    <SharedFormSection v-if="change" panel :title="t('vendor.agreements.sections.starts')">
      <SharedFormField name="starts" :label="t('vendor.agreements.fields.starts')" :help="draft.starts === 'renewal' ? t('vendor.agreements.startsOn.renewalHint', { date: change.renewal_at ? formatBusinessDate(change.renewal_at) : t('app.notAvailable') }) : t(change.in_trial ? 'vendor.agreements.startsOn.trialHint' : 'vendor.agreements.startsOn.nowHint')" :error="errors.starts" submitted>
        <SharedSegmentedControl v-model="draft.starts" :items="startItems" :label="t('vendor.agreements.fields.starts')" :disabled="disabled" />
      </SharedFormField>
    </SharedFormSection>
  </div>
</template>
