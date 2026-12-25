import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { StatementLinkSchema } from '@liwan/contracts'
import { canReach } from '../utils/accessPolicy'
import { canUse, hasFeature } from '../modules/registry'
import { errorKeyFor } from './paymentErrors'

const LINKS_MANAGE = 'payments.links.manage'
const PAYMENTS_FEATURE = 'payments.enabled'

export const statementLinkKeys = {
  record: (companyId: number | undefined, customerId: number) => ['payments', 'statement-link', { companyId, customerId }] as const,
}

const LINK_ERROR_KEYS: Readonly<Record<string, string>> = {
  link_access_required: 'payments.statementLink.errors.accessRequired',
  statement_off: 'payments.statementLink.errors.off',
  conflict: 'payments.statementLink.errors.conflict',
}

export function statementLinkErrorKey(error: unknown): string | null {
  return errorKeyFor(error, LINK_ERROR_KEYS)
}

export type StatementLinkAction = 'issue' | 'rotate' | 'revoke'

/**
 * A customer's statement link as staff manage it. `shown` is for a user who holds `payments.links.manage` with the
 * payments feature on, until the server refuses the read for lack of access; `writable` adds that both are open for
 * writing. The server has the last word: the right to manage links and read invoices, or the system administrator setting,
 * is needed in the root company, and in every active branch to issue or replace the link and be told its address
 * (`can_issue`). Without the latter an issued link can only be withdrawn.
 */
export function useStatementLink(customerId: MaybeRefOrGetter<number>) {
  const { $api } = useApi()
  const { me } = useMe()
  const qc = useQueryClient()
  const reachable = computed(() => canReach(me.value, LINKS_MANAGE) && hasFeature(me.value, PAYMENTS_FEATURE))
  const writable = computed(() => canUse(me.value, LINKS_MANAGE, true) && hasFeature(me.value, PAYMENTS_FEATURE, true))
  const key = computed(() => statementLinkKeys.record(me.value?.company?.id, toValue(customerId)))
  const path = () => `/api/v1/payments/statements/${toValue(customerId)}`
  const query = useQuery({
    queryKey: key,
    enabled: reachable,
    queryFn: () => $api(path(), { schema: StatementLinkSchema }),
    retry: false,
  })
  // A refusal of the first read hides the card; once a link was read, a later refusal is told on it.
  const shown = computed(() => reachable.value && !(!query.data.value && (query.error.value as { code?: unknown } | null)?.code === 'link_access_required'))
  const write = useMutation({
    mutationFn: (action: StatementLinkAction) => $api(action === 'rotate' ? `${path()}/rotate` : path(), {
      method: action === 'revoke' ? 'DELETE' : 'POST', schema: StatementLinkSchema,
    }),
    onSuccess: saved => qc.setQueryData(key.value, saved),
    onError: () => qc.invalidateQueries({ queryKey: key.value, exact: true }),
  })
  return { shown, writable, query, write }
}
