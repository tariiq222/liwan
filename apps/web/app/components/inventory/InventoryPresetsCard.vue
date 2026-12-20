<script setup lang="ts">
import type { InventoryPresetKey, InventorySettings, InventorySettingsPreset } from '@liwan/contracts'
import { saveErrorMessage } from '@/utils/formFeedback'
import { ApiError } from '@/composables/useApi'
import { inventoryErrorMessage } from '@/composables/inventory/inventoryErrors'
import { inventoryPresetChanges, PRESET_KEY_NAMESPACE } from '@/composables/inventory/inventoryPresetPreview'
import { useApplyInventoryPreset } from '@/composables/inventory/useInventorySettings'

// Sector presets: a few named bundles that set several settings at once. Choosing one lists what it would change and
// nothing is written until the manager confirms. Applying is an ordinary settings write, so a stale page is refused (409)
// and the card asks the manager to reload the current values first; a refused one (negative stock exists, or a valuation
// switch while stock is held and the books are open) is shown in its own words.
const props = defineProps<{ settings: InventorySettings; presets: InventorySettingsPreset[]; canEdit: boolean; reloadSettings: () => Promise<InventorySettings>; reloadPresets: () => Promise<unknown> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: apply, isPending: saving } = useApplyInventoryPreset()
const selected = ref<InventoryPresetKey | null>(null)
const confirming = ref(false)
const conflict = ref(false)
const reloading = ref(false)
const reloadFailed = ref(false)
const error = ref<unknown>(null)

const preset = computed(() => props.presets.find(candidate => candidate.key === selected.value) ?? null)
const changes = computed(() => preset.value ? inventoryPresetChanges(preset.value, props.settings) : [])
const dirty = computed(() => changes.value.length > 0)
watch(dirty, value => { if (!value) confirming.value = false })
const locked = computed(() => !hydrated.value || !props.canEdit || saving.value || reloading.value)
const options = computed(() => props.presets.map(item => ({
  value: item.key,
  label: item.matches ? `${t(`inventory.settings.presets.${item.key}`)} (${t('inventory.settings.presets.current')})` : t(`inventory.settings.presets.${item.key}`),
  description: t(`inventory.settings.presets.${item.key}Hint`),
})))
const message = computed(() => error.value ? inventoryErrorMessage(error.value, t, failure => saveErrorMessage(failure, t('errors.generic'), t('errors.saveUncertain'))) : '')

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
    await apply({ preset: preset.value, settings: props.settings })
    selected.value = null
    confirming.value = false
  } catch (failure) {
    error.value = failure
    conflict.value = failure instanceof ApiError && failure.status === 409 && failure.code === 'conflict'
    confirming.value = false
  }
}
</script>

<template>
  <SharedSettingsCard id="presets" :title="t('inventory.settings.presets.title')" :description="t('inventory.settings.presets.hint')" :can-edit="canEdit" :dirty="dirty" :saving="saving" :reloading="reloading" :conflict="conflict" :reload-failed="reloadFailed" :message="message" :save-label="t('inventory.settings.presets.apply')" @save="confirming = true" @revert="revert" @reload="reload">
    <SharedOptionCards :model-value="selected ?? undefined" :options="options" :disabled="locked" :label="t('inventory.settings.presets.title')" data-testid="inventory-presets" @update:model-value="value => { selected = value as InventoryPresetKey; confirming = false; error = null }" />
    <UAlert v-if="preset && !dirty" color="info" variant="subtle" icon="i-lucide-check" :title="t('inventory.settings.presets.nothingToChange')" data-testid="inventory-preset-same" />
    <div v-else-if="preset" class="grid gap-2" data-testid="inventory-preset-preview">
      <p class="text-sm font-medium text-highlighted">{{ t('inventory.settings.presets.preview', { count: changes.length }, changes.length) }}</p>
      <ul class="grid gap-2">
        <li v-for="change in changes" :key="change.key" class="flex min-w-0 flex-wrap items-center justify-between gap-x-4 gap-y-1 rounded-control border border-default px-3 py-2 text-sm" :data-testid="`inventory-preset-change-${change.key}`">
          <span class="min-w-0 text-highlighted">{{ t(`inventory.settings.${PRESET_KEY_NAMESPACE[change.key]}.title`) }}</span>
          <span class="flex min-w-0 items-center gap-2">
            <span class="text-muted line-through">{{ t(`inventory.settings.${PRESET_KEY_NAMESPACE[change.key]}.${change.from}`) }}</span>
            <UIcon name="i-lucide-arrow-left" class="size-4 shrink-0 text-muted rtl:rotate-0 ltr:rotate-180" aria-hidden="true" />
            <span class="font-medium text-highlighted">{{ t(`inventory.settings.${PRESET_KEY_NAMESPACE[change.key]}.${change.to}`) }}</span>
          </span>
        </li>
      </ul>
    </div>
    <SharedInlineConfirm
      v-if="confirming && preset && dirty"
      color="warning"
      :title="t('inventory.settings.presets.confirmTitle', { name: t(`inventory.settings.presets.${preset.key}`) })"
      :description="t('inventory.settings.presets.confirmBody')"
      :confirm-label="t('inventory.settings.presets.apply')"
      :pending="saving"
      @cancel="confirming = false"
      @confirm="applyPreset"
    />
  </SharedSettingsCard>
</template>
