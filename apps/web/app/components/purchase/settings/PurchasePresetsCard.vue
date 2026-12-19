<script setup lang="ts">
import type { PurchasePresetKey, PurchaseSettings, PurchaseSettingsPreset } from '@liwan/contracts'
import { saveErrorMessage } from '@/utils/formFeedback'
import { ApiError } from '@/composables/useApi'
import { PURCHASE_PRESET_LABEL_KEYS, PURCHASE_PRESET_OPTION_NAMESPACES, purchasePresetChanges } from '@/composables/purchase/purchasePresetPreview'
import { useApplyPurchasePreset } from '@/composables/purchase/usePurchaseApplyPreset'

// Sector presets: named bundles that set several of the settings at once, never the approval mode. Choosing one lists
// what it would change, setting by setting, and nothing is written until the manager confirms. Applying is an ordinary
// settings write, so a stale page is refused (409) and the card asks the manager to reload the current values first.
const props = defineProps<{ settings: PurchaseSettings; presets: PurchaseSettingsPreset[]; canEdit: boolean; reloadSettings: () => Promise<PurchaseSettings>; reloadPresets: () => Promise<unknown> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: apply, isPending: saving } = useApplyPurchasePreset()
const selected = ref<PurchasePresetKey | null>(null)
const confirming = ref(false)
const conflict = ref(false)
const reloading = ref(false)
const reloadFailed = ref(false)
const error = ref<unknown>(null)

const preset = computed(() => props.presets.find(candidate => candidate.key === selected.value) ?? null)
const changes = computed(() => preset.value ? purchasePresetChanges(preset.value, props.settings) : [])
const dirty = computed(() => changes.value.length > 0)
// A save that changed the settings under the choice leaves nothing to confirm.
watch(dirty, (value) => { if (!value) confirming.value = false })
const locked = computed(() => !hydrated.value || !props.canEdit || saving.value || reloading.value)
const options = computed(() => props.presets.map(item => ({
  value: item.key,
  label: item.matches ? `${t(`purchaseSettings.presets.${item.key}`)} (${t('purchaseSettings.presets.current')})` : t(`purchaseSettings.presets.${item.key}`),
  description: t(`purchaseSettings.presets.${item.key}Hint`),
})))
const message = computed(() => error.value ? saveErrorMessage(error.value, t('errors.generic'), t('errors.saveUncertain')) : '')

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
    conflict.value = failure instanceof ApiError && failure.status === 409
    confirming.value = false
  }
}
</script>

<template>
  <SharedSettingsCard id="presets" :title="t('purchaseSettings.presets.title')" :description="t('purchaseSettings.presets.hint')" :can-edit="canEdit" :dirty="dirty" :saving="saving" :reloading="reloading" :conflict="conflict" :reload-failed="reloadFailed" :message="message" :save-label="t('purchaseSettings.presets.apply')" @save="confirming = true" @revert="revert" @reload="reload">
    <SharedOptionCards :model-value="selected ?? undefined" :options="options" :disabled="locked" :label="t('purchaseSettings.presets.title')" data-testid="purchase-presets" @update:model-value="value => { selected = value as PurchasePresetKey; confirming = false; error = null }" />
    <UAlert v-if="preset && !dirty" color="info" variant="subtle" icon="i-lucide-check" :title="t('purchaseSettings.presets.nothingToChange')" data-testid="purchase-preset-same" />
    <div v-else-if="preset" class="grid gap-2" data-testid="purchase-preset-preview">
      <p class="text-sm font-medium text-highlighted">{{ t('purchaseSettings.presets.preview', { count: changes.length }, changes.length) }}</p>
      <ul class="grid gap-2">
        <li v-for="change in changes" :key="change.key" class="flex min-w-0 flex-wrap items-center justify-between gap-x-4 gap-y-1 rounded-control border border-default px-3 py-2 text-sm" :data-testid="`purchase-preset-change-${change.key}`">
          <span class="min-w-0 text-highlighted">{{ t(PURCHASE_PRESET_LABEL_KEYS[change.key]) }}</span>
          <span class="flex min-w-0 items-center gap-2">
            <span class="text-muted line-through">{{ t(`${PURCHASE_PRESET_OPTION_NAMESPACES[change.key]}.${change.from}`) }}</span>
            <UIcon name="i-lucide-arrow-left" class="size-4 shrink-0 text-muted rtl:rotate-0 ltr:rotate-180" aria-hidden="true" />
            <span class="font-medium text-highlighted">{{ t(`${PURCHASE_PRESET_OPTION_NAMESPACES[change.key]}.${change.to}`) }}</span>
          </span>
        </li>
      </ul>
    </div>
    <SharedInlineConfirm
      v-if="confirming && preset && dirty"
      color="warning"
      :title="t('purchaseSettings.presets.confirmTitle', { name: t(`purchaseSettings.presets.${preset.key}`) })"
      :description="t('purchaseSettings.presets.confirmBody')"
      :confirm-label="t('purchaseSettings.presets.apply')"
      :pending="saving"
      @cancel="confirming = false"
      @confirm="applyPreset"
    />
  </SharedSettingsCard>
</template>
