<script setup lang="ts">
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { TICKET_DOCUMENT_CONTEXT, useTicketDocumentAccess, useTicketDocuments } from '@/composables/helpdesk/useTicketBridges'

// The documents filed against one ticket (the desk's bridge to the document library): each links to its page in the
// library, and the action opens the library's create page with this ticket as the document's context. Both
// applications' read rights show the section; filing needs the ticket's write right and the library's manage right.
const props = defineProps<{ ticketId: number }>()
const { t } = useI18n()
const route = useRoute()
const hydrated = useHydrated()
const access = useTicketDocumentAccess()
const list = useTicketDocuments(() => props.ticketId, access.read)
const refused = computed(() => (list.error.value as { status?: number } | null)?.status === 403)
const visible = computed(() => access.read.value && !refused.value)
const documents = computed(() => list.data.value?.items ?? [])
const total = computed(() => list.data.value?.total ?? 0)
const createTo = computed(() => ({ path: '/documents/new', query: { context_kind: TICKET_DOCUMENT_CONTEXT, context_id: String(props.ticketId), ...returnToQuery(route.fullPath) } }))
const documentTo = (id: number) => ({ path: `/documents/${id}`, query: returnToQuery(route.fullPath) })
</script>

<template>
  <SharedRecordSection v-if="visible" variant="panel" :title="t('helpdeskLinks.documents.title')" data-testid="helpdesk-documents">
    <template v-if="access.write.value" #actions>
      <UButton size="xs" color="neutral" variant="outline" icon="i-lucide-plus" :label="t('helpdeskLinks.documents.add')" :to="createTo" :disabled="!hydrated" data-testid="helpdesk-document-add" />
    </template>
    <SharedPageState empty-icon="i-lucide-file-text" :loading="list.isPending.value && list.isFetching.value" :error="list.error.value" :empty="!documents.length" :empty-text="t('helpdeskLinks.documents.empty')" @retry="list.refetch()">
      <ul class="divide-y divide-default" data-testid="helpdesk-document-list">
        <li v-for="document in documents" :key="document.id" class="grid gap-1 py-3 first:pt-0 last:pb-0">
          <NuxtLink :to="documentTo(document.id)" class="min-w-0 truncate font-semibold text-primary hover:underline">{{ document.name }}</NuxtLink>
          <p class="flex flex-wrap gap-x-3 text-sm text-muted">
            <span>{{ t('helpdeskLinks.documents.files', { count: document.file_count }) }}</span>
            <bdi dir="ltr" class="tabular-nums">{{ formatDate(document.write_date) }}</bdi>
          </p>
        </li>
      </ul>
      <p v-if="total > documents.length" class="mt-3 border-t border-default pt-3 text-sm text-muted">{{ t('helpdeskLinks.count', { shown: documents.length, total }) }}</p>
    </SharedPageState>
  </SharedRecordSection>
</template>
