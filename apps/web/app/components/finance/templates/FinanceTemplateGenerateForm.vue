<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import type { FinanceEntryTemplateDetail, JournalEntryDetail } from '@liwan/contracts'
import { useGenerateFinanceTemplateEntry } from '@/composables/finance/useFinanceRecurring'
import PartnerPicker from '../invoices/PartnerPicker.vue'
import { financeErrorMessage } from '../financeErrors'
import { FINANCE_SCHEDULE_FREQUENCIES, isPeriodicSchedule, type FinanceScheduleFrequency } from '../schedule/scheduleModel'
import {
  buildGeneratePayload,
  generateDraftDirty,
  generateDraftFromTemplate,
  hasGenerateErrors,
  templateErrorKey,
  validateGenerateDraft,
  type TemplateGenerateDraft,
} from './templateModel'

// Create panel form over a template record: date, optional ref/partner override, one amount per input line, and optional schedule.
const props = defineProps<{
  template: FinanceEntryTemplateDetail
  backTo: RouteLocationRaw
}>()
const emit = defineEmits<{ created: [entry: JournalEntryDetail] }>()

const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const generate = useGenerateFinanceTemplateEntry()

const baseline = ref<TemplateGenerateDraft>(generateDraftFromTemplate(props.template))
const draft = reactive<TemplateGenerateDraft>(structuredClone(toRaw(baseline.value)))
const attempted = ref(false)
const created = ref(false)
const error = ref('')

const canPost = computed(() => can('finance.entries.post'))
const dirty = computed(() => !created.value && generateDraftDirty(draft, baseline.value))
const errors = computed(() => validateGenerateDraft(draft))
const shown = computed(() => attempted.value ? errors.value : null)
const pending = computed(() => generate.isPending.value)
const off = computed(() => !hydrated.value || pending.value)
const periodic = computed(() => draft.enableSchedule && isPeriodicSchedule(draft.autoPost))

const frequencyItems = computed(() => FINANCE_SCHEDULE_FREQUENCIES.map(value => ({
  value,
  label: t(`finance.recurring.frequency.${value}`),
})))

function setFrequency(value: unknown) {
  const next = value as FinanceScheduleFrequency
  draft.autoPost = next
  if (!isPeriodicSchedule(next)) draft.until = null
}

async function submit() {
  if (off.value) return
  attempted.value = true
  error.value = ''
  if (hasGenerateErrors(errors.value)) return
  try {
    const entry = await generate.mutateAsync({
      templateId: props.template.id,
      body: buildGeneratePayload(draft, props.template.ref),
    })
    created.value = true
    await nextTick()
    emit('created', entry)
  } catch (cause) {
    error.value = financeErrorMessage(cause, templateErrorKey, t)
  }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <UForm novalidate :state="draft" class="liwan-form" method="post" data-testid="finance-template-generate-form" @submit="submit">
    <UAlert v-if="error" role="alert" color="error" variant="subtle" :title="error" data-testid="finance-template-generate-error" />

    <SharedFormSection panel :title="t('finance.recurring.generate.details')">
      <div class="grid gap-4">
        <div class="liwan-auto-grid gap-4">
          <UFormField :label="t('financeAccounting.form.date')" name="finance-generate-date" required :error="shown?.date ? t('financeAccounting.form.dateRequired') : undefined">
            <SharedDateField id="finance-generate-date" v-model="draft.date" :disabled="off" data-testid="finance-generate-date" />
          </UFormField>
          <UFormField :label="t('financeAccounting.form.ref')" name="finance-generate-ref">
            <UInput id="finance-generate-ref" v-model="draft.ref" class="w-full" maxlength="255" :disabled="off" data-testid="finance-generate-ref" />
          </UFormField>
        </div>
        <UFormField :label="t('finance.recurring.generate.partnerOverride')" name="finance-generate-partner" :help="t('finance.recurring.generate.partnerHint')">
          <PartnerPicker v-model="draft.partnerId" kind="any" :disabled="off" :placeholder="t('financeAccounting.form.partnerPlaceholder')" />
        </UFormField>
      </div>
    </SharedFormSection>

    <SharedFormSection panel :title="t('finance.recurring.generate.amountsTitle')" :description="draft.amounts.length ? t('finance.recurring.generate.amountsHint') : undefined">
      <UAlert v-if="!draft.amounts.length" color="info" variant="subtle" icon="i-lucide-calculator" :title="t('finance.recurring.generate.allComputed')" data-testid="finance-generate-all-computed" />
      <div v-else class="grid gap-3">
        <SharedSubCard v-for="(row, index) in draft.amounts" :key="row.sequence" :data-testid="`finance-generate-amount-row-${row.sequence}`">
          <div class="liwan-auto-grid items-end gap-3">
            <div class="grid gap-1">
              <div class="flex flex-wrap items-center gap-2">
                <bdi dir="ltr" class="font-mono text-xs font-semibold text-muted">L{{ row.sequence }}</bdi>
                <span class="text-sm font-medium text-highlighted">{{ row.name }}</span>
                <SharedStatusBadge size="sm" :tone="row.direction === 'debit' ? 'info' : 'neutral'" :label="t(`finance.recurring.templates.directions.${row.direction}`)" />
              </div>
              <p class="text-xs text-muted">{{ row.accountName }}</p>
            </div>
            <UFormField
              :label="t('finance.recurring.generate.amount')"
              :name="`finance-generate-amount-${row.sequence}`"
              required
              :error="shown?.amounts[index] ? t('finance.recurring.generate.amountInvalid') : undefined"
            >
              <UInput
                :id="`finance-generate-amount-${row.sequence}`"
                v-model="row.amount"
                dir="ltr"
                inputmode="decimal"
                class="w-full tabular-nums"
                :disabled="off"
                :data-testid="`finance-generate-amount-${row.sequence}`"
              />
            </UFormField>
          </div>
        </SharedSubCard>
      </div>
    </SharedFormSection>

    <SharedFormSection v-if="canPost" panel :title="t('finance.recurring.generate.scheduleTitle')" :description="t('finance.recurring.generate.scheduleHint')">
      <div class="grid gap-4">
        <USwitch
          v-model="draft.enableSchedule"
          :label="t('finance.recurring.generate.scheduleToggle')"
          :disabled="off"
          data-testid="finance-generate-schedule-toggle"
        />
        <div v-if="draft.enableSchedule" class="liwan-auto-grid gap-4">
          <UFormField :label="t('finance.recurring.schedule.frequency')" name="finance-generate-frequency" required>
            <USelect
              id="finance-generate-frequency"
              :model-value="draft.autoPost"
              :items="frequencyItems"
              class="w-full"
              :disabled="off"
              data-testid="finance-generate-frequency"
              @update:model-value="setFrequency"
            />
          </UFormField>
          <UFormField
            v-if="periodic"
            :label="t('finance.recurring.schedule.until')"
            name="finance-generate-until"
            :help="t('finance.recurring.schedule.untilHint')"
            :error="shown?.untilBeforeDate ? t('finance.recurring.schedule.untilBeforeDate') : undefined"
          >
            <SharedDateField
              id="finance-generate-until"
              v-model="draft.until"
              :min-value="draft.date"
              :disabled="off"
              data-testid="finance-generate-until"
            />
          </UFormField>
        </div>
      </div>
    </SharedFormSection>

    <SharedFormActions>
      <div class="ms-auto flex flex-wrap items-center gap-2">
        <UButton type="button" color="neutral" variant="outline" :to="backTo" :disabled="pending" :label="t('app.cancel')" />
        <UButton type="submit" color="primary" icon="i-lucide-file-plus" :disabled="off" :loading="pending" :label="t('finance.recurring.generate.submit')" data-testid="finance-template-generate-submit" />
      </div>
    </SharedFormActions>
  </UForm>
</template>
