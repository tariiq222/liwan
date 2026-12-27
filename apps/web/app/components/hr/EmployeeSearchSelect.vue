<script setup lang="ts">
import { refDebounced } from '@vueuse/core'
import { hrManagerOptions, retryHrManagerQueries, useHrEmployee, useHrEmployees } from '@/composables/useHrEmployees'

// An employee picker that never holds the whole directory: it asks the server for one page of matches by name
// (`q`, debounced) and looks the chosen employee up by id, so a choice beyond the first page stays in the list.
const props = defineProps<{
  modelValue: number | null
  /** The shown text while nothing is chosen. */
  placeholder: string
  /** A filter or optional field offers this "none / all" item first; a required field leaves it out. */
  anyLabel?: string
  /** Optional pre-fetched options used while the first server page has not arrived yet. */
  initialOptions?: Array<{ id: number; name: string }>
  /** The record's currently saved employee, kept visible even before the lookup finishes. */
  currentOption?: { id: number; name: string } | null
  /** Offer only the employees who may be named a manager. */
  managers?: boolean
  /** Exclude one employee id (for example, an employee cannot be their own manager). */
  excludeId?: number
  id: string
  testId?: string
  disabled?: boolean
}>()
const emit = defineEmits<{ 'update:modelValue': [value: number | null] }>()

const { t } = useI18n()
const PAGE = 50
const ALL = 'all'
const search = ref('')
const debounced = refDebounced(search, 250)
const results = useHrEmployees(computed(() => ({ q: debounced.value.trim() || undefined, limit: PAGE, managers: props.managers || undefined })))
const selected = useHrEmployee(computed(() => props.modelValue))
const hasError = computed(() => Boolean(results.error?.value || (props.modelValue !== null && selected.error?.value)))
const items = computed(() => {
  const found = results.data.value?.items ?? props.initialOptions ?? []
  const options = hrManagerOptions({
    employees: found,
    searchResults: results.data.value?.items ?? [],
    selected: selected.data.value,
    currentManager: props.currentOption,
    search: debounced.value,
    excludeId: props.excludeId,
  })
  const named = options.map(employee => ({ value: String(employee.id), label: employee.name }))
  return props.anyLabel ? [{ value: ALL, label: props.anyLabel }, ...named] : named
})
const more = computed(() => (results.data.value?.total ?? 0) > (results.data.value?.items.length ?? 0))

function retry() {
  if (props.disabled) return
  retryHrManagerQueries(props.modelValue, () => results.refetch?.(), () => selected.refetch?.())
}
</script>

<template>
  <div class="grid w-full min-w-0 gap-2">
    <USelectMenu
      v-model:search-term="search"
      ignore-filter
      :id="props.id"
      class="w-full"
      value-key="value"
      :model-value="props.modelValue ? String(props.modelValue) : undefined"
      :items="items"
      :placeholder="props.placeholder"
      :search-input="{ placeholder: t('hr.employeePicker.search'), icon: 'i-lucide-search' }"
      :disabled="props.disabled"
      :data-testid="props.testId"
      @update:model-value="emit('update:modelValue', $event && $event !== ALL ? Number($event) : null)"
    >
      <template v-if="more" #content-bottom>
        <p class="border-t border-default px-3 py-2 text-xs text-muted">{{ t('hr.employeePicker.more') }}</p>
      </template>
    </USelectMenu>
    <UAlert v-if="hasError" role="alert" color="error" variant="subtle" :title="t('hr.employeePicker.loadError')">
      <template #actions>
        <UButton type="button" color="neutral" variant="outline" size="sm" :disabled="props.disabled" :label="t('app.retry')" @click="retry" />
      </template>
    </UAlert>
  </div>
</template>
