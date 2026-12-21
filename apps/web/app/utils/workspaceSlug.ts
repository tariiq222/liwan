// The client's quick read of a workspace address before it asks the server. The full rule, including the reserved
// names, lives in packages/commercial-contracts/src/workspace-slug.ts and is enforced by the control plane; this file
// only avoids a round trip for an address that cannot be valid.

const SHAPE = /^[a-z0-9](?:[a-z0-9]|-(?!-))*[a-z0-9]$/
const MIN = 3
const MAX = 30

export function workspaceSlugShapeOk(slug: string): boolean {
  return slug.length >= MIN && slug.length <= MAX && SHAPE.test(slug) && !/^[0-9]+$/.test(slug)
}
