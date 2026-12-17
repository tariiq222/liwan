<script setup lang="ts">
import type { FinanceFiscalPositionDetail } from '@liwan/contracts'
import { saveErrorMessage } from '@/utils/formFeedback'
import { useCreateFiscalPosition, usePatchFiscalPosition } from '@/composables/finance/useFiscalPositions'
import { useSetupTaxes } from '@/composables/finance/useFinanceRecords'
import {
  fiscalPositionCreate,
  fiscalPositionDraft,
  fiscalPositionDraftDirty,
  fiscalPositionErrorReason,
  fiscalPositionMappingProblem,
  fiscalPositionPatch,
  fiscalPositionValid,
  newFiscalPositionMapping,
} from './fiscalPositionForms'
import { archiveErrorKey } from './recordForms'

// Create or edit a fiscal position and its tax-replacement edges.
// Automatic localization positions keep their name and protected localization edges locked; additional mappings
// may be added as long as stock localization treatment stays intact.
const props = defineProps<{ position?: FinanceFiscalPositionDetail }>()
const emit = defineEmits<{ done: [id: number]; cancel: []; reload: [] }>()
const { t } = useI18n()
const { can } = useAccess()
const { me } = useMe()
const hydrated = useHydrated()
const baseline = fiscalPositionDraft(props.position)
const draft = reactive(fiscalPositionDraft(props.position))
const submitted = ref(false)
const dirty = computed(() => !submitted.value && fiscalPositionDraftDirty(draft, baseline))
const failure = ref<unknown>(null)
const { mutateAsync: create, isPending: creating } = useCreateFiscalPosition()
const { mutateAsync: patch, isPending: patching } = usePatchFiscalPosition()
const pending = computed(() => creating.value || patching.value)
const isProtected = computed(() => !!props.position?.protected)
const mappingProblem = computed(() => fiscalPositionMappingProblem(draft.mappings))
const valid = computed(() => fiscalPositionValid(draft))

const ownerCompanyId = computed(() => props.position?.company.id ?? me.value?.company.id)
const sourceTaxesQuery = useSetupTaxes(
  computed(() => ({
    archived: 'false' as const,
    include_ancestors: 'true',
    ...(ownerCompanyId.value ? { company_id: ownerCompanyId.value } : {}),
    limit: 100,
    offset: 0,
  })),
  () => can('finance.taxes.read'),
)
const destinationTaxesQuery = useSetupTaxes(
  computed(() => ({
    archived: 'false' as const,
    ...(ownerCompanyId.value ? { company_id: ownerCompanyId.value } : {}),
    limit: 100,
    offset: 0,
  })),
  () => can('finance.taxes.read'),
)

function buildTaxItems(
  taxes: readonly { id: number; name: string; type_tax_use: 'sale' | 'purchase' }[] | undefined,
  fallbackRefs: readonly { id: number; name: string }[],
) {
  const byId = new Map<number, string>()
  for (const tax of taxes ?? []) {
    byId.set(tax.id, `${tax.name} (${t(`financeRecords.taxes.uses.${tax.type_tax_use}`)})`)
  }
  for (const refItem of fallbackRefs) {
    if (!byId.has(refItem.id)) byId.set(refItem.id, refItem.name)
  }
  return [...byId].map(([id, label]) => ({ value: String(id), label }))
}

const sourceTaxItems = computed(() => buildTaxItems(
  sourceTaxesQuery.data.value?.items,
  (props.position?.mappings ?? []).map(edge => edge.source),
))
const destinationTaxItems = computed(() => buildTaxItems(
  destinationTaxesQuery.data.value?.items,
  (props.position?.mappings ?? []).map(edge => edge.destination),
))

const failureReason = computed(() => fiscalPositionErrorReason(failure.value))
const failureMessage = computed(() => {
  if (!failure.value) return ''
  const key = archiveErrorKey(failure.value)
  return key ? t(key) : saveErrorMessage(failure.value, t('errors.generic'), t('errors.saveUncertain'))
})

function addMapping() {
  draft.mappings.push(newFiscalPositionMapping())
}

function removeMapping(index: number) {
  if (draft.mappings[index]?.protected) return
  draft.mappings.splice(index, 1)
}

function pickTax(index: number, side: 'sourceTaxId' | 'destinationTaxId', value: unknown) {
  const row = draft.mappings[index]
  if (!row || row.protected) return
  row[side] = value ? Number(value) : null
}

async function submit() {
  if (!hydrated.value || pending.value || !valid.value) return
  failure.value = null
  try {
    let savedId: number
    if (props.position) {
      const changes = fiscalPositionPatch(props.position, draft)
      if (changes) {
        const updated = await patch({ id: props.position.id, patch: changes })
        savedId = updated.id
      } else {
        savedId = props.position.id
      }
    } else {
      const created = await create(fiscalPositionCreate(draft))
      savedId = created.id
    }
    submitted.value = true
    await nextTick()
    emit('done', savedId)
  } catch (error) {
    failure.value = error
  }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <UForm :state="draft" class="liwan-form" method="post" :loading-auto="false" novalidate data-testid="finance-record-fiscal-position-form" @submit="submit">
    <UAlert
      v-if="failure"
      role="alert"
      color="error" variant="subtle"
      :title="t('financeRecords.saveError')"
      :description="failureMessage"
      data-testid="finance-fiscal-position-error"
    >
      <template v-if="failureReason === 'shared_tax_mapping' || failureReason === 'conflict'" #actions>
        <UButton
          v-if="failureReason === 'shared_tax_mapping' && can('finance.taxes.manage')"
          color="neutral"
          variant="outline"
          size="sm"
          icon="i-lucide-percent"
          to="/settings/apps/finance/taxes/new"
          :label="t('financeRecords.fiscalPositions.actions.createDedicatedTax')"
          data-testid="finance-fiscal-position-create-tax"
        />
        <UButton
          v-if="failureReason === 'conflict' && position"
          type="button"
          color="neutral"
          variant="outline"
          size="sm"
          icon="i-lucide-refresh-cw"
          :label="t('financeRecords.fiscalPositions.actions.reloadLatest')"
          data-testid="finance-fiscal-position-reload"
          @click="failure = null; emit('reload')"
        />
      </template>
    </UAlert>

    <UAlert
      v-if="isProtected"
      color="info"
      variant="subtle"
      icon="i-lucide-lock"
      :description="t('financeRecords.fiscalPositions.protectedEditNote')"
      data-testid="finance-fiscal-position-protected-note"
    />

    <div class="liwan-auto-grid">
      <UFormField :label="t('financeRecords.fiscalPositions.form.name')" name="finance-fiscal-position-name" required>
        <UInput
          id="finance-fiscal-position-name"
          v-model="draft.name"
          class="w-full"
          :disabled="!hydrated || isProtected"
          required
          data-testid="finance-fiscal-position-name"
        />
      </UFormField>
    </div>

    <fieldset class="grid gap-3">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <legend class="text-sm font-semibold text-highlighted">{{ t('financeRecords.fiscalPositions.form.mappings') }}</legend>
        <p class="text-xs text-muted">{{ t('financeRecords.fiscalPositions.form.mappingsHint') }}</p>
      </div>

      <p v-if="!draft.mappings.length" class="text-sm text-muted" data-testid="finance-fiscal-position-mappings-empty">
        {{ t('financeRecords.fiscalPositions.form.mappingsEmpty') }}
      </p>

      <SharedSubCard
        v-for="(row, index) in draft.mappings"
        :key="row.key"
        :data-testid="`finance-fiscal-position-mapping-${index}`"
      >
        <div class="flex flex-wrap items-end gap-3">
          <div class="liwan-auto-grid min-w-0 flex-1 items-end">
            <UFormField :label="t('financeRecords.fiscalPositions.form.sourceTax')" :name="`finance-fpos-source-${index}`" required>
              <USelect
                :id="`finance-fpos-source-${index}`"
                class="w-full"
                :model-value="row.sourceTaxId ? String(row.sourceTaxId) : undefined"
                :items="sourceTaxItems"
                :placeholder="t('financeRecords.fiscalPositions.form.selectTax')"
                :loading="sourceTaxesQuery.isLoading.value"
                :disabled="!hydrated || row.protected"
                :data-testid="`finance-fpos-source-${index}`"
                @update:model-value="value => pickTax(index, 'sourceTaxId', value)"
              />
            </UFormField>
            <UFormField :label="t('financeRecords.fiscalPositions.form.destinationTax')" :name="`finance-fpos-dest-${index}`" required>
              <USelect
                :id="`finance-fpos-dest-${index}`"
                class="w-full"
                :model-value="row.destinationTaxId ? String(row.destinationTaxId) : undefined"
                :items="destinationTaxItems"
                :placeholder="t('financeRecords.fiscalPositions.form.selectTax')"
                :loading="destinationTaxesQuery.isLoading.value"
                :disabled="!hydrated || row.protected"
                :data-testid="`finance-fpos-dest-${index}`"
                @update:model-value="value => pickTax(index, 'destinationTaxId', value)"
              />
            </UFormField>
          </div>
          <div class="flex items-center gap-2 pb-1">
            <SharedStatusBadge
              v-if="row.protected"
              size="sm"
              tone="primary"
              :label="t('financeRecords.fiscalPositions.protectedEdge')"
              :data-testid="`finance-fpos-locked-${index}`"
            />
            <UButton
              v-else
              type="button"
              color="neutral"
              variant="ghost"
              icon="i-lucide-trash-2"
              :disabled="!hydrated"
              :aria-label="t('financeRecords.fiscalPositions.form.removeMapping', { row: index + 1 })"
              :data-testid="`finance-fpos-remove-${index}`"
              @click="removeMapping(index)"
            />
          </div>
        </div>
      </SharedSubCard>

      <p
        v-if="mappingProblem && mappingProblem !== 'incomplete'"
        class="text-sm text-error"
        role="alert"
        data-testid="finance-fiscal-position-mapping-problem"
      >
        {{ t(`financeRecords.fiscalPositions.validation.${mappingProblem}`) }}
      </p>

      <div>
        <UButton
          type="button"
          color="neutral"
          variant="outline"
          icon="i-lucide-plus"
          :disabled="!hydrated"
          :label="t('financeRecords.fiscalPositions.form.addMapping')"
          data-testid="finance-fiscal-position-add-mapping"
          @click="addMapping"
        />
      </div>
    </fieldset>

    <UAlert
      v-if="position?.member_taxes.length"
      color="info"
      variant="subtle"
      icon="i-lucide-info"
      :title="t('financeRecords.fiscalPositions.detail.memberTaxesTitle')"
      :description="t('financeRecords.fiscalPositions.detail.memberTaxesPreserved', { count: position.member_taxes.length }, position.member_taxes.length)"
    />

    <SharedFormActions>
      <div class="ms-auto flex items-center gap-2">
        <UButton type="button" color="neutral" variant="outline" :disabled="pending" :label="t('app.cancel')" @click="emit('cancel')" />
        <UButton
          type="submit"
          color="primary"
          :disabled="!hydrated || !valid"
          :loading="pending"
          :label="t(props.position ? 'app.saveChanges' : 'app.create')"
          data-testid="finance-record-fiscal-position-save"
        />
      </div>
    </SharedFormActions>
  </UForm>
</template>
