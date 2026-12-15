<script setup lang="ts">
import type { FinanceSettings, FinanceSettingsPreset, FinanceSettingsPresetKey } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { saveErrorMessage } from '@/utils/formFeedback'
import { financePresetChanges, financePresetPatch, useSaveFinanceSettings } from '@/composables/finance/useFinanceSettings'

// Sector presets: named bundles that set several sections at once. Choosing one lists what it would change and nothing is
// written until the manager confirms. Applying is the ordinary settings write, so a stale page is refused (409) and the
// card asks for a reload of the current values first.
const props = defineProps<{ settings: FinanceSettings; presets: FinanceSettingsPreset[]; canEdit: boolean; reloadSettings: () => Promise<FinanceSettings>; reloadPresets: () => Promise<unknown> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: apply, isPending: saving } = useSaveFinanceSettings()
const selected = ref<FinanceSettingsPresetKey | null>(null)
const confirming = ref(false)
const conflict = ref(false)
const reloading = ref(false)
const reloadFailed = ref(false)
const error = ref<unknown>(null)

const preset = computed(() => props.presets.find(candidate => candidate.key === selected.value) ?? null)
const changes = computed(() => preset.value ? financePresetChanges(preset.value, props.settings) : [])
const dirty = computed(() => changes.value.length > 0)
// A save that changed the settings under the choice leaves nothing to confirm.
watch(dirty, value => { if (!value) confirming.value = false })
const locked = computed(() => !hydrated.value || !props.canEdit || saving.value || reloading.value)
const options = computed(() => props.presets.map(item => ({
  value: item.key,
  label: item.matches ? `${t(`finance.sections.presets.${item.key}`)} (${t('finance.sections.presets.current')})` : t(`finance.sections.presets.${item.key}`),
  description: t(`finance.sections.presets.${item.key}Hint`),
})))
const message = computed(() => error.value ? saveErrorMessage(error.value, t('errors.generic'), t('errors.saveUncertain')) : '')
const stateLabel = (on: boolean) => t(on ? 'finance.sections.on' : 'finance.sections.off')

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
</script>

<template>
  <SharedSettingsCard id="presets" :title="t('finance.sections.presets.title')" :description="t('finance.sections.presets.hint')" :can-edit="canEdit" :dirty="dirty" :saving="saving" :reloading="reloading" :conflict="conflict" :reload-failed="reloadFailed" :message="message" :save-label="t('finance.sections.presets.apply')" @save="confirming = true" @revert="revert" @reload="reload">
    <SharedOptionCards :model-value="selected ?? undefined" :options="options" :disabled="locked" :label="t('finance.sections.presets.title')" data-testid="finance-presets" @update:model-value="value => { selected = value as FinanceSettingsPresetKey; confirming = false; error = null }" />
    <UAlert v-if="preset && !dirty" color="info" variant="subtle" icon="i-lucide-check" :title="t('finance.sections.presets.nothingToChange')" data-testid="finance-preset-same" />
    <div v-else-if="preset" class="grid gap-2" data-testid="finance-preset-preview">
      <p class="text-sm font-medium text-highlighted">{{ t('finance.sections.presets.preview', { count: changes.length }) }}</p>
      <ul class="grid gap-2">
        <li v-for="change in changes" :key="change.key" class="flex min-w-0 flex-wrap items-center justify-between gap-x-4 gap-y-1 rounded-control border border-default px-3 py-2 text-sm" :data-testid="`finance-preset-change-${change.key}`">
          <span class="min-w-0 text-highlighted">{{ t(`finance.sections.modules.${change.key}.title`) }}</span>
          <span class="flex min-w-0 items-center gap-2">
            <span class="text-muted line-through">{{ stateLabel(change.from) }}</span>
            <UIcon name="i-lucide-arrow-left" class="size-4 shrink-0 text-muted rtl:rotate-0 ltr:rotate-180" aria-hidden="true" />
            <span class="font-medium text-highlighted">{{ stateLabel(change.to) }}</span>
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
  </SharedSettingsCard>
</template>
