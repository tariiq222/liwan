import { z } from 'zod'

// Wire shapes of /api/v1/inbox/board/layout: where the company placed the nodes of the auto-reply board. Layout only.
// They mirror odoo-addons/liwan_inbox/serializers/board.py and the PATCH body of controllers/board.py (strict objects).

const Id = z.number().int().positive()
const Count = z.number().int().nonnegative()
const list = <T extends z.ZodType>(item: T) => z.object({ items: z.array(item), total: Count }).strict()
const MAX_COORDINATE = 20000
const Coordinate = z.number().int().min(-MAX_COORDINATE).max(MAX_COORDINATE)

// A fixed node is named by `key`, a rule group by `rule_id`. `x` is the offset of the node's centre from the board
// axis, positive toward the inline end; `y` is its top edge.
export const InboxBoardNodeSchema = z.object({
  key: z.string().regex(/^[a-z][a-z0-9_]{0,31}$/).nullable(),
  rule_id: Id.nullable(),
  x: Coordinate,
  y: Coordinate,
}).strict().refine(node => (node.key === null) !== (node.rule_id === null), 'a node has either a key or a rule_id')

export const InboxBoardLayoutSchema = list(InboxBoardNodeSchema)

// PATCH moves the named nodes only and answers the whole layout.
export const InboxBoardLayoutPatchSchema = z.object({
  nodes: z.array(InboxBoardNodeSchema).min(1).max(100),
}).strict()

export type InboxBoardNode = z.infer<typeof InboxBoardNodeSchema>
export type InboxBoardLayout = z.infer<typeof InboxBoardLayoutSchema>
export type InboxBoardLayoutPatch = z.infer<typeof InboxBoardLayoutPatchSchema>
