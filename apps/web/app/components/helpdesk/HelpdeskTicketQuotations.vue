<script setup lang="ts">
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import { ticketBridgeErrorMessage, useCreateTicketQuotation, useTicketQuotationAccess, useTicketQuotations } from '@/composables/helpdesk/useTicketBridges'
import { formatCurrency } from '@/utils/formatCurrency'

// The quotations of one ticket (the desk's bridge to Sales): number, state and total of each, linking to its page in
// Sales, and the action that writes a new quotation for the ticket's customer. The server lists only the rows the
// caller may read in Sales. A closed ticket and a ticket without a customer take no quotation, and the card says why;
// `hasCustomer` is false only for a guest requester, and the server answers for an employee's ticket.
const props = defineProps<{ ticketId: number; closed: boolean; hasCustomer: boolean }>()
const { t, locale } = useI18n()
const route = useRoute()
const hydrated = useHydrated()
const toast = useToast()
const access = useTicketQuotationAccess()
const list = useTicketQuotations(() => props.ticketId, access.read)
const create = useCreateTicketQuotation()
const STATE_TONE = { draft: 'neutral', sent: 'info', sale: 'success', cancel: 'destructive' } as const
const refused = computed(() => (list.error.value as { status?: number } | null)?.status === 403)
const visible = computed(() => access.read.value && !refused.value)
const blocked = computed(() => (props.closed ? 'closed' : props.hasCustomer ? null : 'noCustomer'))
const quotations = computed(() => list.data.value?.items ?? [])
const total = computed(() => list.data.value?.total ?? 0)
const failure = ref('')
const quotationTo = (id: number) => ({ path: `/sales/${id}`, query: returnToQuery(route.path) })

async function add() {
  failure.value = ''
  try {
    const created = await create.mutateAsync({ ticketId: props.ticketId })
    toast.add({ title: t('helpdeskLinks.quotations.added'), color: 'success' })
    // The quotation's page goes back to this ticket (the ticket is a registered record source of the Sales page).
    await navigateTo(quotationTo(created.id))
  } catch (error) {
    failure.value = ticketBridgeErrorMessage(error, t)
  }
}
</script>

<template>
  <SharedRecordSection v-if="visible" variant="panel" :title="t('helpdeskLinks.quotations.title')" data-testid="helpdesk-quotations">
    <template v-if="access.write.value && !blocked" #actions>
      <UButton size="xs" color="neutral" variant="outline" icon="i-lucide-plus" :label="t('helpdeskLinks.quotations.add')" :loading="create.isPending.value" :disabled="!hydrated || create.isPending.value" data-testid="helpdesk-quotation-add" @click="add" />
    </template>
    <div class="grid gap-4">
      <p v-if="access.write.value && blocked" class="text-sm text-muted" data-testid="helpdesk-quotations-blocked">{{ t(`helpdeskLinks.quotations.blocked.${blocked}`) }}</p>
      <UAlert v-if="failure" role="alert" color="error" variant="subtle" :description="failure" data-testid="helpdesk-quotation-error" />
      <SharedPageState empty-icon="i-lucide-receipt-text" :loading="list.isPending.value && list.isFetching.value" :error="list.error.value" :empty="!quotations.length" :empty-text="t('helpdeskLinks.quotations.empty')" @retry="list.refetch()">
        <ul class="divide-y divide-default" data-testid="helpdesk-quotation-list">
          <li v-for="quotation in quotations" :key="quotation.id" class="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 py-3 first:pt-0 last:pb-0">
            <NuxtLink :to="quotationTo(quotation.id)" class="min-w-0 truncate font-semibold text-primary hover:underline"><bdi dir="ltr">{{ quotation.name }}</bdi></NuxtLink>
            <SharedStatusBadge :tone="STATE_TONE[quotation.state]" :label="t(`helpdeskLinks.quotations.state.${quotation.state}`)" size="sm" />
            <bdi dir="ltr" class="text-sm tabular-nums text-muted">{{ formatCurrency(quotation.amount_total, quotation.currency, locale) }}</bdi>
          </li>
        </ul>
        <p v-if="total > quotations.length" class="mt-3 border-t border-default pt-3 text-sm text-muted">{{ t('helpdeskLinks.count', { shown: quotations.length, total }) }}</p>
      </SharedPageState>
    </div>
  </SharedRecordSection>
</template>
