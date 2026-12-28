<script setup lang="ts">
import type { FinanceSettings, FinanceSettingsPreset, FinanceSettingsPresetKey } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { saveErrorMessage } from '@/utils/formFeedback'
import { useCreateDefaultFinanceApprovalProcess } from '@/composables/finance/useFinanceApprovals'
import { financePresetChanges, financePresetPatch, useSaveFinanceSettings, type FinancePresetChange } from '@/composables/finance/useFinanceSettings'

// Sector presets: named bundles that set several sections and vendor-bill segregation at once (presets never enable
// approval workflows). Choosing one lists what it would change and nothing is written until the manager confirms.
const props = defineProps<{ settings: FinanceSettings; presets: FinanceSettingsPreset[]; canEdit: boolean; reloadSettings: () => Promise<FinanceSettings>; reloadPresets: () => Promise<unknown> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: apply, isPending: saving } = useSaveFinanceSettings()
const createDefault = useCreateDefaultFinanceApprovalProcess()
const selected = ref<FinanceSettingsPresetKey | null>(null)
const confirming = ref(false)
const conflict = ref(false)
const reloading = ref(false)
const reloadFailed = ref(false)
const error = ref<unknown>(null)
const defaultCreated = ref(false)

const preset = computed(() => props.presets.find(candidate => candidate.key === selected.value) ?? null)
const changes = computed(() => preset.value ? financePresetChanges(preset.value, props.settings) : [])
const dirty = computed(() => changes.value.length > 0)
const inheritedSegregation = computed(() => Boolean(preset.value?.values.policy?.vendor_bill && (props.settings.policy_inherited || props.settings.policy_read_only)))
const canCreateDefaultProcess = computed(() => props.canEdit && props.settings.modules.approvals && !props.settings.policy_inherited && !props.settings.policy_read_only && props.settings.policy.vendor_bill.process_id === null)
// A save that changed the settings under the choice leaves nothing to confirm.
watch(dirty, value => { if (!value) confirming.value = false })
const locked = computed(() => !hydrated.value || !props.canEdit || saving.value || reloading.value || createDefault.isPending.value)
const options = computed(() => props.presets.map(item => ({
  value: item.key,
  label: item.matches ? `${t(`finance.sections.presets.${item.key}`)} (${t('finance.sections.presets.current')})` : t(`finance.sections.presets.${item.key}`),
  description: t(`finance.sections.presets.${item.key}Hint`),
})))
const message = computed(() => error.value ? saveErrorMessage(error.value, t('errors.generic'), t('errors.saveUncertain')) : '')
const changeLabel = (change: FinancePresetChange) => {
  if (change.kind === 'module') return t(`finance.sections.modules.${change.key}.title`)
  if (change.kind === 'cheques_postdated') return t('financeCheques.settings.postdated')
  if (change.kind === 'credit_open_cheques') return t('finance.sections.presets.creditOpenCheques')
  return t(change.kind === 'credit_limit_mode' ? 'finance.sections.presets.creditLimitMode' : 'finance.sections.presets.vendorBillSegregation')
}
const changeValue = (change: FinancePresetChange, side: 'from' | 'to') => {
  if (change.kind === 'module') return t(change[side] ? 'finance.sections.on' : 'finance.sections.off')
  if (change.kind === 'cheques_postdated') return t(change[side] === 'on' ? 'finance.sections.on' : 'finance.sections.off')
  if (change.kind === 'credit_open_cheques') return t(`finance.settings.creditLimits.openCheques.options.${change[side]}`)
  return t(change.kind === 'credit_limit_mode'
    ? `finance.settings.creditLimits.mode.options.${change[side]}`
    : `finance.settings.approvals.segregation.${change[side]}`)
}

function revert() { selected.value = null; confirming.value = false; error.value = null }
async function reload() {
  reloading.value = true
  reloadFailed.value = false
  try {
    await Promise.all([props.reloadSettings(), props.reloadPresets()])
    conflict.value = false
    error.value = null
  } catch { reloadFailed.value = true } finally { reloading.value = false }
}
async function applyPreset() {
  if (!preset.value || locked.value) return
  error.value = null
  try {
    await apply(financePresetPatch(preset.value, props.settings))
    selected.value = null
    confirming.value = false
  } catch (failure) {
    error.value = failure
    conflict.value = failure instanceof ApiError && failure.status === 409
    confirming.value = false
  }
}
async function createVendorBillDefault() {
  if (locked.value || !canCreateDefaultProcess.value) return
  error.value = null
  defaultCreated.value = false
  try {
    await createDefault.mutateAsync({ kind: 'vendor_bill', revision: props.settings.revision })
    defaultCreated.value = true
  } catch (failure) {
    error.value = failure
    conflict.value = failure instanceof ApiError && failure.status === 409
  }
}
</script>

<template>
  <SharedSettingsCard id="presets" :title="t('finance.sections.presets.title')" :description="t('finance.sections.presets.hint')" :can-edit="canEdit" :dirty="dirty" :saving="saving" :reloading="reloading" :conflict="conflict" :reload-failed="reloadFailed" :message="message" :save-label="t('finance.sections.presets.apply')" @save="confirming = true" @revert="revert" @reload="reload">
    <SharedOptionCards :model-value="selected ?? undefined" :options="options" :disabled="locked" :label="t('finance.sections.presets.title')" data-testid="finance-presets" @update:model-value="value => { selected = value as FinanceSettingsPresetKey; confirming = false; error = null }" />
    <UAlert v-if="inheritedSegregation" color="info" variant="subtle" icon="i-lucide-info" :title="t('finance.sections.presets.segregationInheritedNote', { company: settings.policy_source.name })" data-testid="finance-preset-inherited-note" />
    <UAlert v-if="preset && !dirty" color="info" variant="subtle" icon="i-lucide-check" :title="t('finance.sections.presets.nothingToChange')" data-testid="finance-preset-same" />
    <div v-else-if="preset" class="grid gap-2" data-testid="finance-preset-preview">
      <p class="text-sm font-medium text-highlighted">{{ t('finance.sections.presets.preview', { count: changes.length }) }}</p>
      <ul class="grid gap-2">
        <li v-for="change in changes" :key="change.key" class="flex min-w-0 flex-wrap items-center justify-between gap-x-4 gap-y-1 rounded-control border border-default px-3 py-2 text-sm" :data-testid="`finance-preset-change-${change.key}`">
          <span class="min-w-0 text-highlighted">{{ changeLabel(change) }}</span>
          <span class="flex min-w-0 items-center gap-2">
            <span class="text-muted line-through">{{ changeValue(change, 'from') }}</span>
            <UIcon name="i-lucide-arrow-left" class="size-4 shrink-0 text-muted rtl:rotate-0 ltr:rotate-180" aria-hidden="true" />
            <span class="font-medium text-highlighted">{{ changeValue(change, 'to') }}</span>
          </span>
        </li>
      </ul>
    </div>
    <SharedInlineConfirm
      v-if="confirming && preset && dirty"
      color="warning"
      :title="t('finance.sections.presets.confirmTitle', { name: t(`finance.sections.presets.${preset.key}`) })"
      :description="t('finance.sections.presets.confirmBody')"
      :confirm-label="t('finance.sections.presets.apply')"
      :pending="saving"
      @cancel="confirming = false"
      @confirm="applyPreset"
    />
    <SharedSubCard v-if="canEdit" class="flex flex-wrap items-center justify-between gap-3" data-testid="finance-preset-approvals-hint">
      <p class="min-w-0 flex-1 text-sm text-muted">
        {{ t(settings.modules.approvals ? 'finance.sections.presets.approvalsHintOn' : 'finance.sections.presets.approvalsHintOff') }}
      </p>
      <div class="flex flex-wrap items-center gap-2">
        <UButton
          v-if="canCreateDefaultProcess"
          color="neutral"
          variant="outline"
          size="sm"
          icon="i-lucide-plus"
          :disabled="locked"
          :loading="createDefault.isPending.value"
          :label="t('finance.sections.presets.createDefaultProcess')"
          data-testid="finance-preset-create-default-process"
          @click="createVendorBillDefault"
        />
        <UButton
          v-if="settings.modules.approvals"
          color="neutral"
          variant="ghost"
          size="sm"
          icon="i-lucide-sliders-horizontal"
          to="/settings/apps/finance?tab=compliance#approvals"
          :label="t('finance.sections.presets.configureApprovals')"
        />
      </div>
    </SharedSubCard>
    <UAlert v-if="defaultCreated" color="success" variant="subtle" icon="i-lucide-check-circle-2" :title="t('finance.settings.approvals.process.created')" data-testid="finance-preset-default-created" />
  </SharedSettingsCard>
</template>
