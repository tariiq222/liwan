<script setup lang="ts">
import type { InboxBoardUnit } from '@/composables/inbox/inboxBoardNodes'

// A step as its title and the condition it runs under: a kind without content of its own, or one the user may not read.
const props = defineProps<{ unit: InboxBoardUnit; stop: (id: string) => Record<string, unknown> }>()
const { t } = useI18n()
const locked = computed(() => props.unit.state === 'locked')
/** What the title opens; a locked step opens nothing. */
const opened = computed(() => props.unit.stops[0])
</script>

<template>
  <div v-bind="opened === undefined ? {} : props.stop(opened)" class="flex w-72 items-start gap-3" :data-testid="`inbox-board-${props.unit.id}`">
    <span class="flex size-8 shrink-0 items-center justify-center rounded-tile bg-elevated text-muted">
      <UIcon :name="locked ? 'i-lucide-lock' : props.unit.icon" class="size-4" aria-hidden="true" />
    </span>
    <div class="min-w-0 wrap-anywhere">
      <p class="text-sm font-semibold text-highlighted">{{ props.unit.label }}</p>
      <p class="text-xs text-muted">{{ props.unit.condition }}</p>
      <p v-if="locked" class="mt-1 text-xs text-muted">{{ t('inboxBoard.locked') }}</p>
    </div>
  </div>
</template>
