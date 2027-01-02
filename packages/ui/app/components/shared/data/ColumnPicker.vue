<script setup lang="ts">
// The «الأعمدة» button of a list toolbar: a popover with one checkbox per column, fed by `useTableColumns`.
// It goes in the `actions` slot of the embedded `SharedFilterBar` in the card's filter row. It holds no choice of its own.
import type { ColumnState } from '../../../composables/useTableColumns'

const props = defineProps<{ choices: ColumnState[] }>()
const emit = defineEmits<{ toggle: [id: string, visible: boolean] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const noteId = useId()
</script>

<template>
  <UPopover modal :content="{ align: 'end' }" :ui="{ content: 'w-56 p-3' }">
    <UButton
      type="button"
      color="neutral"
      variant="outline"
      icon="i-lucide-columns-3"
      data-slot="column-picker-button"
      :label="t('app.columns')"
      :disabled="!hydrated"
    />
    <template #content>
      <div class="max-h-[min(60vh,32rem)] space-y-3 overflow-y-auto" role="group" data-slot="column-picker-content" :aria-label="t('app.columns')">
        <UCheckbox
          v-for="column in props.choices"
          :key="column.id"
          :label="column.label"
          :model-value="column.visible"
          :disabled="column.locked"
          :aria-describedby="column.locked ? `${noteId}-${column.id}` : undefined"
          @update:model-value="emit('toggle', column.id, $event === true)"
        >
          <template v-if="column.locked" #description>
            <span :id="`${noteId}-${column.id}`">{{ t('app.columnLocked') }}</span>
          </template>
        </UCheckbox>
      </div>
    </template>
  </UPopover>
</template>
