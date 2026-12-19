<script setup lang="ts">
import type { InventoryClosingPost, InventoryClosingPreview } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { inventoryErrorMessage } from '@/composables/inventory/inventoryErrors'
import { formatClosingAmount } from '@/composables/inventory/inventoryFormat'
import { closingEntryPath } from '@/composables/inventory/inventoryPaths'
import { usePostInventoryClosing } from '@/composables/inventory/useInventoryValuation'
import { saveErrorMessage } from '@/utils/formFeedback'

// Posts the closing the page previewed. The post repeats the preview's digest; when stock or prices moved meanwhile the server
// refuses (409 `closing_changed`) and the page reads the preview again, so what is posted is always what was reviewed. A posted
// closing has no undo: the books are corrected by the next closing, so the button asks once. The result links to its entry.
const props = defineProps<{ preview: InventoryClosingPreview; canClose: boolean; current: boolean }>()
const emit = defineEmits<{ refresh: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: post, isPending } = usePostInventoryClosing()
const confirming = ref(false)
const failure = ref('')
const result = ref<InventoryClosingPost | null>(null)
const postable = computed(() => props.canClose && props.current && props.preview.blockers.length === 0 && props.preview.lines.length > 0)
const locked = computed(() => !hydrated.value || isPending.value || !postable.value)
watch(() => props.preview.digest, () => { confirming.value = false })

async function submit() {
  if (locked.value) return
  failure.value = ''
  try {
    result.value = await post({ date: props.preview.date, digest: props.preview.digest })
    confirming.value = false
  } catch (error) {
    confirming.value = false
    failure.value = inventoryErrorMessage(error, t, cause => saveErrorMessage(cause, t('errors.generic'), t('errors.saveUncertain')))
    if (error instanceof ApiError && error.status === 409) emit('refresh')
  }
}
</script>

<template>
  <div class="grid gap-3" data-testid="inventory-closing-actions">
    <UAlert v-if="result" color="success" variant="subtle" icon="i-lucide-circle-check" :title="t('inventory.valuation.posted.title', { name: result.entry.name })" data-testid="inventory-closing-result">
      <template #description>
        <span class="flex flex-wrap items-center gap-x-4 gap-y-1">
          <span>{{ t('inventory.valuation.posted.totals', { amount: formatClosingAmount(result.totals.debit) }) }}</span>
          <NuxtLink :to="closingEntryPath(result.entry.id)" class="font-medium underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary" data-testid="inventory-closing-entry-link">{{ t('inventory.valuation.posted.open') }}</NuxtLink>
        </span>
      </template>
    </UAlert>
    <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="failure" data-testid="inventory-closing-error" />
    <SharedInlineConfirm
      v-if="confirming && postable"
      color="warning"
      :title="t('inventory.valuation.confirmTitle', { date: preview.date })"
      :description="t('inventory.valuation.confirmBody')"
      :confirm-label="t('inventory.valuation.post')"
      :pending="isPending"
      @cancel="confirming = false"
      @confirm="submit"
    />
    <div class="flex flex-wrap items-center gap-3">
      <p class="text-xs text-muted" data-testid="inventory-closing-hint">{{ canClose ? t('inventory.valuation.postHint') : t('inventory.valuation.postForbidden') }}</p>
      <UButton class="ms-auto" color="primary" icon="i-lucide-lock" :disabled="locked" :loading="isPending" :label="t('inventory.valuation.post')" data-testid="inventory-closing-post" @click="confirming = true" />
    </div>
  </div>
</template>
