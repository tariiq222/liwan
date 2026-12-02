<script setup lang="ts">
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { useAiMemory, useForgetAiNotes } from '@/composables/ai/useAiMemory'

// What the assistant remembers about how this employee likes to work. Only they see these notes and can delete them;
// the assistant saves a note when it learns a lasting preference, never a copy of a record.
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const notes = useAiMemory()
const { mutateAsync: forget, isPending } = useForgetAiNotes()
const confirming = ref<number | 'all' | null>(null)

async function remove(target: number | 'all') {
  try {
    await forget(target === 'all' ? null : target)
    confirming.value = null
    toast.add({ title: t('ai.memory.deleted'), color: 'success' })
  } catch {
    toast.add({ title: t('errors.generic'), color: 'error' })
  }
}
</script>

<template>
  <SharedPageContainer>
    <SharedPageHeader :title="t('ai.memory.title')" back-to="/ai" :back-label="t('ai.title')" />
    <SharedPageState empty-icon="i-lucide-brain" v-if="!notes.data.value" :loading="notes.isLoading.value" :error="notes.error.value" :empty="true" @retry="notes.refetch()" />
    <SharedRecordSection v-else variant="panel" :title="t('ai.memory.notes', { count: notes.data.value.total }, notes.data.value.total)" :description="t('ai.memory.description')" data-testid="ai-memory">
      <template v-if="notes.data.value.items.length" #actions>
        <UButton v-if="confirming !== 'all'" type="button" color="error" variant="outline" size="sm" :label="t('ai.memory.deleteAll')" :disabled="!hydrated || isPending" @click="confirming = 'all'" />
      </template>
      <div class="grid gap-2">
        <SharedInlineConfirm v-if="confirming === 'all'" :title="t('ai.memory.deleteAllTitle')" :confirm-label="t('ai.memory.deleteAll')" :pending="isPending" @cancel="confirming = null" @confirm="remove('all')" />
        <SharedEmptyState icon="i-lucide-brain" v-if="!notes.data.value.items.length" :title="t('ai.memory.empty')" :description="t('ai.memory.emptyHint')" />
        <template v-for="note in notes.data.value.items" :key="note.id">
          <SharedInlineConfirm v-if="confirming === note.id" :title="t('ai.memory.deleteTitle')" :description="note.content" :confirm-label="t('ai.memory.delete')" :pending="isPending" @cancel="confirming = null" @confirm="remove(note.id)" />
          <SharedSubCard v-else>
            <div class="flex items-start justify-between gap-(--liwan-gap-card)">
              <div class="grid min-w-0 gap-1">
                <p class="break-words text-sm">{{ note.content }}</p>
                <p class="text-xs text-muted"><time :datetime="note.created_at">{{ formatDate(note.created_at) }}</time></p>
              </div>
              <UButton type="button" color="error" variant="ghost" size="sm" square class="liwan-touch-target pointer-coarse:min-h-11 pointer-coarse:min-w-11" icon="i-lucide-trash-2" :aria-label="t('ai.memory.delete')" :disabled="!hydrated || isPending" @click="confirming = note.id" />
            </div>
          </SharedSubCard>
        </template>
      </div>
    </SharedRecordSection>
  </SharedPageContainer>
</template>
