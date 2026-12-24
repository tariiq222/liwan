<script setup lang="ts">
import type { HrExpenseCategory, HrExpenseCategoryPatch } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'
import { saveErrorMessage } from '@/utils/formFeedback'
import { NO_RECORD, withCurrent, type FinanceChoice } from '@/utils/payrollFinanceSettings'

// The expense categories manager of the HR settings: rename, set whether a receipt is required, archive and restore,
// and add a category. With the finance bridge each row also names the expense account (and the analytic account) its
// lines are posted to. A row edit saves with the revision it started from, so a concurrent change answers 409 even
// after a background refetch; a 409 locks the card until the list is reloaded.
const props = defineProps<{
  categories: HrExpenseCategory[]
  canEdit: boolean
  /** The chart of accounts and the analytic accounts, each null when the user cannot read them. */
  accounts: FinanceChoice[] | null
  analyticAccounts: FinanceChoice[] | null
  reloadCategories: () => Promise<unknown>
}>()
const { t } = useI18n()
const hydrated = useHydrated()
const { locked: supportLocked, reason: supportReason } = useApprovalSettingsLock()
const create = useCreateHrExpenseCategory()
const patch = usePatchHrExpenseCategory()

const POLICY = 'policy'
const revisions = ref<Record<number, number>>({})
const newName = ref('')
const savingId = ref<number | null>(null)
const failure = ref<unknown>(null)
const reloading = ref(false)
const reloadGeneration = ref(0)

const rows = computed(() => [...props.categories].sort((a, b) => a.sequence - b.sequence || a.name.localeCompare(b.name)))
const conflict = computed(() => failure.value instanceof ApiError && failure.value.status === 409 && failure.value.code === 'conflict')
const busy = computed(() => create.isPending.value || savingId.value !== null || reloading.value || conflict.value)
const locked = computed(() => !hydrated.value || !props.canEdit || busy.value)
// While any category, archived included, has its own receipt rule, the list itself is an approval setting for a locked
// support account: no add, rename, archive or restore. The finance accounts stay open.
const listLocked = computed(() => supportLocked.value && props.categories.some(category => category.requires_receipt !== null))
const message = computed(() => failure.value ? (conflict.value ? t('hrExpenses.categories.conflict') : saveErrorMessage(failure.value, t('errors.generic'), t('errors.saveUncertain'))) : '')
const receiptItems = computed(() => [POLICY, 'required', 'optional'].map(value => ({ value, label: t(`hrExpenses.categories.receiptOption.${value}`) })))
const receiptValue = (category: HrExpenseCategory) => category.requires_receipt === null ? POLICY : category.requires_receipt ? 'required' : 'optional'
const accountItems = (choices: FinanceChoice[], current: { id: number; name: string } | null) =>
  [{ value: NO_RECORD, label: t('hrExpenses.categories.noAccount') }, ...withCurrent(choices, current).map(choice => ({ value: String(choice.id), label: choice.code ? `${choice.code} ${choice.name}` : choice.name }))]
const recordId = (value: string) => value === NO_RECORD ? null : Number(value)

function captureRevision(category: HrExpenseCategory) {
  if (revisions.value[category.id] === undefined) revisions.value = { ...revisions.value, [category.id]: category.revision }
}
function clearRevision(id: number) {
  if (revisions.value[id] === undefined) return
  const { [id]: _cleared, ...rest } = revisions.value
  revisions.value = rest
}
function releaseRevision(id: number, event?: FocusEvent) {
  if (event?.currentTarget instanceof HTMLElement && event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget)) return
  if (savingId.value !== id && !conflict.value) clearRevision(id)
}

async function run(id: number | null, action: () => Promise<unknown>) {
  if (locked.value) return
  failure.value = null
  savingId.value = id
  try {
    await action()
  } catch (error) { failure.value = error } finally { savingId.value = null }
}
async function save(category: HrExpenseCategory, change: Omit<HrExpenseCategoryPatch, 'revision'>) {
  const revision = revisions.value[category.id] ?? category.revision
  await run(category.id, async () => {
    await patch.mutateAsync({ id: category.id, body: { ...change, revision } })
    clearRevision(category.id)
  })
}
const saveName = (category: HrExpenseCategory, name: string) => !listLocked.value && name.trim() && name.trim() !== category.name ? save(category, { name: name.trim() }) : undefined
// The receipt rule is an approval setting.
const saveReceipt = (category: HrExpenseCategory, value: string) => supportLocked.value ? undefined : save(category, { requires_receipt: value === POLICY ? null : value === 'required' })
const saveAccount = (category: HrExpenseCategory, value: string) => save(category, { account_id: recordId(value) })
const saveAnalytic = (category: HrExpenseCategory, value: string) => save(category, { analytic_account_id: recordId(value) })
const setActive = (category: HrExpenseCategory, active: boolean) => listLocked.value ? undefined : save(category, { active })
async function addCategory() {
  const name = newName.value.trim()
  if (!name || listLocked.value) return
  await run(null, async () => {
    await create.mutateAsync({ name })
    newName.value = ''
  })
}
async function reload() {
  if (reloading.value) return
  reloading.value = true
  try {
    await props.reloadCategories()
    revisions.value = {}
    failure.value = null
    reloadGeneration.value += 1
  } catch (error) { failure.value = error } finally { reloading.value = false }
}
</script>

<template>
  <SharedSettingsList
    id="expense-categories"
    data-testid="hr-expense-categories"
    :title="t('hrExpenses.categories.title')"
    :description="t('hrExpenses.categories.hint')"
    :can-edit="canEdit"
    :message="message"
    :empty="!rows.length"
    :adding="create.isPending.value"
    :add-disabled="busy || !newName.trim()"
    @add="addCategory"
  >
    <template v-if="conflict || supportReason" #before>
      <UAlert v-if="supportReason" color="info" variant="subtle" icon="i-lucide-info" :title="supportReason" />
      <UButton v-if="conflict" class="justify-self-start" color="neutral" variant="outline" :label="t('hrExpenses.categories.reload')" :loading="reloading" :disabled="!hydrated || reloading" data-testid="hr-expense-categories-reload" @click="reload" />
    </template>
    <SharedSettingsListRow
      v-for="category in rows"
      :key="`${category.id}-${reloadGeneration}`"
      :name="category.name"
      :active="category.active"
      :can-edit="canEdit && !listLocked"
      :busy="busy"
      :data-testid="`hr-expense-category-${category.id}`"
      @focusin="captureRevision(category)"
      @focusout="releaseRevision(category.id, $event)"
      @rename="name => saveName(category, name)"
      @toggle="active => setActive(category, active)"
    >
      <USelect class="w-44" :model-value="receiptValue(category)" :items="receiptItems" :aria-label="t('hrExpenses.categories.receipt')" :disabled="locked || supportLocked || !category.active" @update:model-value="saveReceipt(category, String($event))" />
      <USelect
        v-if="category.finance && accounts"
        class="w-56"
        :model-value="category.finance.account ? String(category.finance.account.id) : NO_RECORD"
        :items="accountItems(accounts, category.finance.account)"
        :aria-label="t('hrExpenses.categories.account')"
        :disabled="locked || !category.active"
        @update:model-value="saveAccount(category, String($event))"
      />
      <USelect
        v-if="category.finance && analyticAccounts"
        class="w-56"
        :model-value="category.finance.analytic_account ? String(category.finance.analytic_account.id) : NO_RECORD"
        :items="accountItems(analyticAccounts, category.finance.analytic_account)"
        :aria-label="t('hrExpenses.categories.analytic')"
        :disabled="locked || !category.active"
        @update:model-value="saveAnalytic(category, String($event))"
      />
    </SharedSettingsListRow>
    <template v-if="!listLocked" #add>
      <UInput v-model="newName" class="min-w-40 flex-1" :placeholder="t('hrExpenses.categories.namePlaceholder')" :aria-label="t('hrExpenses.categories.name')" :maxlength="100" :disabled="!hydrated || busy" />
    </template>
  </SharedSettingsList>
</template>
