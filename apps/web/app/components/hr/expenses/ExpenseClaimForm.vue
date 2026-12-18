<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import type { HrCustody, HrExpenseCategory, HrExpenseClaim } from '@liwan/contracts'
import { localIsoDay } from '@liwan/ui/app/utils/formatDate'
import { ApiError } from '@/composables/useApi'
import {
  checkExpenseLines,
  draftExpenseTotal,
  expenseLineDrafts,
  formatExpenseAmount,
  hrExpenseErrorMessage,
  newExpenseLineDraft,
  type ExpenseLineDraft,
  type ExpenseLineField,
} from '@/utils/hrExpenses'

// The claim form, inside the /hr/expenses/new create panel and the /hr/expenses/<id>/edit page of a draft. A new claim
// starts with one empty line and the claimant's own employee record; saving sends the whole set of lines, so a line
// removed here is deleted with its receipts. Receipts are uploaded per line on the claim page once the lines exist.
// The page owns the navigation after the save.
const props = defineProps<{
  /** The draft being edited; absent for a new claim. */
  claim?: HrExpenseClaim
  categories: HrExpenseCategory[]
  /** The issued custody of the claimant; empty when custody is off, which hides the custody funding. */
  custodies: HrCustody[]
  currency: string
  backTo: RouteLocationRaw
}>()
const emit = defineEmits<{ saved: [claim: HrExpenseClaim] }>()

const { t, te, locale } = useI18n()
const hydrated = useHydrated()
const create = useCreateHrExpenseClaim()
const patch = usePatchHrExpenseClaim()
const pending = computed(() => create.isPending.value || patch.isPending.value)

const date = ref<string | null>(props.claim?.date ?? localIsoDay())
const funding = ref<'out_of_pocket' | 'custody'>(props.claim?.funding ?? 'out_of_pocket')
const custodyId = ref<string | undefined>(props.claim?.custody ? String(props.claim.custody.id) : undefined)
const lines = ref<ExpenseLineDraft[]>(props.claim ? expenseLineDrafts(props.claim.lines) : [newExpenseLineDraft(date.value)])
const attempted = ref(false)
const saved = ref(false)
const error = ref('')
const serverField = ref('')

const categoryItems = computed(() => props.categories.map(category => ({ value: String(category.id), label: category.name })))
const fundingItems = computed(() => (['out_of_pocket', 'custody'] as const).map(value => ({ value, label: t(`hrExpenses.funding.${value}`) })))
const custodyItems = computed(() => {
  const current = props.claim?.custody
  const own = props.custodies.map(custody => ({ value: String(custody.id), label: `${custody.name} · ${formatExpenseAmount(custody.balance, custody.currency, locale.value)}` }))
  return current && !own.some(item => item.value === String(current.id)) ? [...own, { value: String(current.id), label: current.name }] : own
})
const showFunding = computed(() => props.custodies.length > 0 || funding.value === 'custody')
const checked = computed(() => checkExpenseLines(lines.value))
const total = computed(() => formatExpenseAmount(draftExpenseTotal(lines.value), props.currency, locale.value))
const custodyError = computed(() => attempted.value && funding.value === 'custody' && !custodyId.value ? t('hrExpenses.form.custodyRequired') : undefined)
const snapshot = () => JSON.stringify([date.value, funding.value, custodyId.value, lines.value.map(({ key: _key, ...line }) => line)])
const initial = snapshot()
const dirty = computed(() => !saved.value && snapshot() !== initial)

function lineError(index: number, field: ExpenseLineField) {
  if (!attempted.value || !checked.value.problems[index]?.[field]) return undefined
  return t(`hrExpenses.form.errors.${field}`)
}
function addLine() {
  lines.value = [...lines.value, newExpenseLineDraft(date.value)]
}
function removeLine(key: string) {
  lines.value = lines.value.filter(line => line.key !== key)
}
function fieldError(field: string) {
  return serverField.value === field ? error.value : undefined
}

async function submit() {
  if (!hydrated.value || pending.value) return
  attempted.value = true
  error.value = ''
  serverField.value = ''
  if (checked.value.problems.some(found => Object.keys(found).length > 0) || custodyError.value || !date.value) return
  const body = {
    date: date.value,
    funding: funding.value,
    custody_id: funding.value === 'custody' ? Number(custodyId.value) : null,
    lines: checked.value.lines,
  }
  try {
    const claim = props.claim
      ? await patch.mutateAsync({ id: props.claim.id, body: { ...body, revision: props.claim.revision } })
      : await create.mutateAsync(body)
    saved.value = true
    await nextTick()
    emit('saved', claim)
  } catch (cause) {
    error.value = hrExpenseErrorMessage(cause, t, te)
    serverField.value = cause instanceof ApiError ? cause.field ?? '' : ''
  }
}
</script>

<template>
  <UForm novalidate :state="{ date, funding, custodyId, lines }" class="liwan-form" method="post" data-testid="hr-expense-form" @submit="submit">
    <SharedUnsavedChanges :dirty="dirty" />
    <UAlert v-if="error && !serverField" role="alert" color="error" variant="subtle" :title="error" data-testid="hr-expense-form-error" />
    <SharedFormSection panel :title="t('hrExpenses.form.details')">
      <div class="liwan-auto-grid gap-4">
        <UFormField :label="t('hrExpenses.form.date')" name="hr-expense-date" required :error="attempted && !date ? t('hrExpenses.form.errors.date') : fieldError('date')">
          <SharedDateField id="hr-expense-date" v-model="date" :disabled="!hydrated || pending" />
        </UFormField>
        <UFormField v-if="showFunding" :label="t('hrExpenses.form.funding')" name="hr-expense-funding" :hint="t('hrExpenses.form.fundingHint')">
          <USelect id="hr-expense-funding" v-model="funding" class="w-full" :items="fundingItems" :disabled="!hydrated || pending" data-testid="hr-expense-funding" />
        </UFormField>
        <UFormField v-if="funding === 'custody'" :label="t('hrExpenses.form.custody')" name="hr-expense-custody" required :error="custodyError ?? fieldError('custody_id')">
          <USelect id="hr-expense-custody" v-model="custodyId" class="w-full" :items="custodyItems" :placeholder="t('hrExpenses.form.chooseCustody')" :disabled="!hydrated || pending" data-testid="hr-expense-custody" />
        </UFormField>
      </div>
    </SharedFormSection>
    <SharedFormSection panel :title="t('hrExpenses.form.lines')" :description="t('hrExpenses.form.linesHint')">
      <ol class="grid gap-3" data-testid="hr-expense-lines">
        <SharedSubCard v-for="(line, index) in lines" :key="line.key" as="li" class="grid gap-3" :data-testid="`hr-expense-line-${index}`">
          <div class="liwan-auto-grid gap-3">
            <UFormField :label="t('hrExpenses.form.lineDate')" :name="`hr-expense-line-date-${index}`" required :error="lineError(index, 'date')">
              <SharedDateField :id="`hr-expense-line-date-${index}`" v-model="line.date" :disabled="!hydrated || pending" />
            </UFormField>
            <UFormField :label="t('hrExpenses.form.category')" :name="`hr-expense-line-category-${index}`" required :error="lineError(index, 'category')">
              <USelect :id="`hr-expense-line-category-${index}`" v-model="line.categoryId" class="w-full" :items="categoryItems" :placeholder="t('hrExpenses.form.chooseCategory')" :disabled="!hydrated || pending" />
            </UFormField>
            <SharedMoneyField
              v-model="line.amount"
              :name="`hr-expense-line-amount-${index}`"
              :label="t('hrExpenses.form.amount')"
              :unit="currency"
              required
              :error="lineError(index, 'amount') ?? false"
              :submitted="attempted"
              :disabled="!hydrated || pending"
            />
          </div>
          <div class="liwan-auto-grid gap-3">
            <UFormField :label="t('hrExpenses.form.description')" :name="`hr-expense-line-description-${index}`" required :error="lineError(index, 'description')">
              <UInput :id="`hr-expense-line-description-${index}`" v-model="line.description" class="w-full" :maxlength="500" :disabled="!hydrated || pending" />
            </UFormField>
            <UFormField :label="t('hrExpenses.form.merchant')" :name="`hr-expense-line-merchant-${index}`">
              <UInput :id="`hr-expense-line-merchant-${index}`" v-model="line.merchant" class="w-full" :maxlength="200" :disabled="!hydrated || pending" />
            </UFormField>
          </div>
          <div class="flex justify-end">
            <UButton type="button" color="error" variant="ghost" size="sm" icon="i-lucide-trash-2" :label="t('hrExpenses.form.removeLine')" :disabled="!hydrated || pending" :data-testid="`hr-expense-line-remove-${index}`" @click="removeLine(line.key)" />
          </div>
        </SharedSubCard>
      </ol>
      <div class="mt-3 flex flex-wrap items-center justify-between gap-3">
        <UButton type="button" color="neutral" variant="outline" icon="i-lucide-plus" :label="t('hrExpenses.form.addLine')" :disabled="!hydrated || pending" data-testid="hr-expense-add-line" @click="addLine" />
        <p class="text-sm font-semibold text-highlighted" data-testid="hr-expense-form-total">{{ t('hrExpenses.form.total') }}: <span class="tabular-nums">{{ total }}</span></p>
      </div>
    </SharedFormSection>
    <SharedFormActions>
      <span class="text-xs text-muted">{{ t('hrExpenses.form.requiredHint') }}</span>
      <div class="ms-auto flex flex-wrap items-center gap-2">
        <UButton type="button" color="neutral" variant="outline" :to="props.backTo" :label="t('app.cancel')" />
        <UButton type="submit" color="primary" :disabled="!hydrated || pending" :loading="pending" :label="t(props.claim ? 'hrExpenses.form.save' : 'hrExpenses.form.create')" data-testid="hr-expense-submit" />
      </div>
    </SharedFormActions>
  </UForm>
</template>
