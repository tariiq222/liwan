<script setup lang="ts">
import { refDebounced } from '@vueuse/core'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { HelpdeskTicketPageSchema, HelpdeskTicketSchema, type HelpdeskTicketRow } from '@liwan/contracts'
import { isolateLtr } from '@liwan/ui/app/utils/formatDate'
import { helpdeskKeys } from '@/composables/helpdesk/helpdeskKeys'
import { joinList } from '@/utils/listFormat'

// Merge duplicates into this ticket: search another ticket by its number or subject, tick the ones it absorbs, and the
// server moves their attachments and closes them as duplicates. The section stays on the page, never a dialog.
const props = defineProps<{ ticketId: number }>()
const emit = defineEmits<{ merged: [] }>()
const { t } = useI18n()
const { $api } = useApi()
const qc = useQueryClient()
const hydrated = useHydrated()
const search = ref('')
const term = refDebounced(search, 250)
const selected = ref<HelpdeskTicketRow[]>([])
const confirming = ref(false)
const failure = ref<string | null>(null)

watch(() => props.ticketId, () => {
  selected.value = []
  confirming.value = false
  failure.value = null
})

const results = useQuery({
  queryKey: computed(() => [...helpdeskKeys.list({ merge: term.value }), 'merge'] as const),
  queryFn: () => $api('/api/v1/helpdesk/tickets', {
    query: { q: term.value, state: 'open', limit: 8 }, schema: HelpdeskTicketPageSchema,
  }),
})
const selectedIds = computed(() => new Set(selected.value.map(row => row.id)))
const items = computed(() => (results.data.value?.items ?? []).filter(row => row.id !== props.ticketId))
const rows = computed(() => items.value.filter(row => !selectedIds.value.has(row.id)))
const searching = computed(() => results.isPending.value || results.isFetching.value)
const chosenSummary = computed(() => joinList(selected.value.map(row => `${isolateLtr(row.number)} · ${row.subject}`), t))

const merge = useMutation({
  mutationFn: (sourceIds: number[]) => $api(`/api/v1/helpdesk/tickets/${props.ticketId}/merge`, {
    method: 'POST', body: { source_ids: sourceIds }, schema: HelpdeskTicketSchema,
  }),
  onSuccess: async () => {
    selected.value = []
    confirming.value = false
    search.value = ''
    await qc.invalidateQueries({ queryKey: helpdeskKeys.all })
    emit('merged')
  },
})

function choose(row: HelpdeskTicketRow, value: boolean | 'indeterminate') {
  if (value !== true || selectedIds.value.has(row.id)) return
  selected.value = [...selected.value, row]
}

function remove(id: number) {
  selected.value = selected.value.filter(row => row.id !== id)
  if (!selected.value.length) confirming.value = false
}

async function submit() {
  if (!hydrated.value || merge.isPending.value || !selected.value.length) return
  failure.value = null
  try {
    await merge.mutateAsync(selected.value.map(row => row.id))
  } catch (cause) {
    confirming.value = false
    failure.value = cause instanceof Error ? cause.message : t('helpdesk.merge.failed')
  }
}
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('helpdesk.merge.title')" data-testid="helpdesk-merge">
    <template #actions>
      <UButton
        color="neutral"
        variant="outline"
        size="sm"
        icon="i-lucide-git-merge"
        :disabled="!hydrated || !selected.length || confirming || merge.isPending.value"
        :loading="merge.isPending.value"
        :label="t('helpdesk.merge.submit', { count: selected.length }, selected.length)"
        data-testid="helpdesk-merge-submit"
        @click="confirming = true"
      />
    </template>
    <p class="text-sm text-muted">{{ t('helpdesk.merge.hint') }}</p>
    <SharedInlineConfirm
      v-if="confirming && selected.length"
      class="mt-3"
      color="warning"
      :title="t('helpdesk.merge.confirmTitle', { count: selected.length }, selected.length)"
      :description="t('helpdesk.merge.confirmBody', { tickets: chosenSummary })"
      :confirm-label="t('helpdesk.merge.confirmAction')"
      :pending="merge.isPending.value"
      :disabled="!hydrated || merge.isPending.value"
      data-testid="helpdesk-merge-confirm"
      @confirm="submit"
      @cancel="confirming = false"
    />
    <UInput
      v-model="search"
      class="mt-2 w-full"
      icon="i-lucide-search"
      :placeholder="t('helpdesk.merge.search')"
      :aria-label="t('helpdesk.merge.search')"
      :disabled="!hydrated || merge.isPending.value"
      data-testid="helpdesk-merge-search"
    />
    <ul
      v-if="selected.length"
      class="mt-2 flex flex-col divide-y divide-default rounded-control border border-default bg-elevated/40"
      :aria-label="t('helpdesk.merge.selected')"
      data-testid="helpdesk-merge-selected"
    >
      <li
        v-for="row in selected"
        :key="row.id"
        class="flex items-center justify-between gap-3 px-3 py-2"
        :data-testid="`helpdesk-merge-chosen-${row.id}`"
      >
        <span class="min-w-0 truncate text-sm"><bdi dir="ltr">{{ row.number }}</bdi> · {{ row.subject }}</span>
        <UButton
          type="button"
          color="neutral"
          variant="ghost"
          size="xs"
          square
          icon="i-lucide-x"
          :aria-label="t('helpdesk.merge.remove', { number: row.number })"
          :disabled="!hydrated || merge.isPending.value"
          :data-testid="`helpdesk-merge-remove-${row.id}`"
          @click="remove(row.id)"
        />
      </li>
    </ul>
    <SharedLoadingSkeleton v-if="searching && !rows.length" :count="2" data-testid="helpdesk-merge-loading" />
    <SharedErrorState
      v-else-if="results.error.value"
      :error="results.error.value"
      :title="t('helpdesk.merge.searchFailed')"
      data-testid="helpdesk-merge-search-error"
      @retry="results.refetch()"
    />
    <ul
      v-else-if="rows.length"
      class="mt-2 flex max-h-56 flex-col divide-y divide-default overflow-y-auto rounded-control border border-default"
      data-testid="helpdesk-merge-results"
    >
      <li v-for="row in rows" :key="row.id" class="flex items-center justify-between gap-3 px-3 py-2">
        <span class="min-w-0 truncate text-sm"><bdi dir="ltr">{{ row.number }}</bdi> · {{ row.subject }}</span>
        <UCheckbox :model-value="false" :aria-label="row.number" :disabled="!hydrated || merge.isPending.value" :data-testid="`helpdesk-merge-${row.id}`" @update:model-value="value => choose(row, value)" />
      </li>
    </ul>
    <p v-else-if="term && !items.length" class="mt-2 text-sm text-muted" data-testid="helpdesk-merge-empty">{{ t('app.noResults') }}</p>
    <p v-if="failure" class="mt-2 text-sm text-error" role="alert" data-testid="helpdesk-merge-error">{{ failure }}</p>
  </SharedRecordSection>
</template>
