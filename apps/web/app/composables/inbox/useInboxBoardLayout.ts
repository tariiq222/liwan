import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { InboxBoardLayoutSchema, type InboxBoardLayout, type InboxBoardNode } from '@liwan/contracts'
import type { FlowBoardPoint } from '@liwan/ui/app/utils/flowBoard'
import { ruleIdOfUnit, ruleUnitId } from './inboxBoardNodes'
import { inboxAutomationKeys } from './useInboxAutomation'

const LAYOUT = '/api/v1/inbox/board/layout'
const layoutKey = ['inbox', 'board-layout'] as const
/** The farthest a node is stored from the board's origin on each axis (`Coordinate` of the contract). */
const MAX_COORDINATE = 20000

const unitOf = (node: InboxBoardNode) => (node.rule_id === null ? node.key! : ruleUnitId(node.rule_id))
const clamp = (value: number) => Math.min(MAX_COORDINATE, Math.max(-MAX_COORDINATE, value))
function nodeAt(unitId: string, { x, y }: FlowBoardPoint): InboxBoardNode {
  const ruleId = ruleIdOfUnit(unitId)
  return { key: ruleId === null ? unitId : null, rule_id: ruleId, x: clamp(x), y: clamp(y) }
}
const listed = (items: InboxBoardNode[]): InboxBoardLayout => ({ items, total: items.length })

/**
 * Where the company placed the steps. A change shows at once and is taken back when the server refuses it. The writes run
 * one after another, and while another one waits an answer is not shown, so it never undoes a newer drag.
 */
export function useInboxBoardLayout(onError: (error: unknown) => void) {
  const { $api } = useApi()
  const qc = useQueryClient()
  const query = useQuery({
    queryKey: layoutKey,
    retry: false,
    queryFn: () => $api(LAYOUT, { schema: InboxBoardLayoutSchema }),
  })

  const last = () => qc.isMutating({ mutationKey: layoutKey }) === 1
  const show = (layout: InboxBoardLayout | undefined) => qc.setQueryData(layoutKey, layout)
  const { mutate } = useMutation({
    mutationKey: layoutKey,
    scope: { id: layoutKey.join('/') },
    /** One moved node, or null for the automatic arrangement. */
    mutationFn: async (node: InboxBoardNode | null) => {
      if (node) return $api(LAYOUT, { method: 'PATCH', body: { nodes: [node] }, schema: InboxBoardLayoutSchema })
      await $api(LAYOUT, { method: 'DELETE' })
      return listed([])
    },
    onMutate: async (node) => {
      await qc.cancelQueries({ queryKey: layoutKey })
      const before = qc.getQueryData<InboxBoardLayout>(layoutKey)
      show(listed(node ? [...(before?.items ?? []).filter(item => unitOf(item) !== unitOf(node)), node] : []))
      return before
    },
    onSuccess: (layout) => { if (last()) show(layout) },
    onError: (error, node, before) => {
      if (last()) {
        show(before)
        void qc.invalidateQueries({ queryKey: layoutKey })
      }
      // The rule may be gone; the board must not keep drawing it.
      if (node?.rule_id) void qc.invalidateQueries({ queryKey: inboxAutomationKeys.rules })
      onError(error)
    },
  })

  return {
    positions: computed<Record<string, FlowBoardPoint>>(() => Object.fromEntries((query.data.value?.items ?? []).map(node => [unitOf(node), { x: node.x, y: node.y }]))),
    ready: computed(() => query.data.value !== undefined),
    error: query.error,
    refetch: query.refetch,
    move: (unitId: string, point: FlowBoardPoint) => mutate(nodeAt(unitId, point)),
    arrange: () => mutate(null),
  }
}
