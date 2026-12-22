import { PLATFORM_DEMOS_NOT_BUILT, PLATFORM_READ_PAGE_SIZE, platformDemoListSchema, platformPageInputSchema } from '@liwan/commercial-contracts/platform/read'
import type { PlatformRoute } from '../routes.js'
import { recordAnswer } from './common.js'

/**
 * The control plane has no demo registry yet (the engine is part DG4a), so there is nothing to query: the list is typed and empty,
 * and it says why. DG4a replaces this handler with the read of its own `demo_sessions` table.
 */
const demosList: PlatformRoute<{ page: number }> = {
  name: 'demos.list',
  method: 'POST',
  pattern: /^\/v1\/platform\/demos$/,
  capability: 'workspaces.read',
  input: platformPageInputSchema,
  target: () => null,
  async handler({ input }) {
    return recordAnswer(platformDemoListSchema, { items: [], total: 0, page: input.page, page_size: PLATFORM_READ_PAGE_SIZE, note: PLATFORM_DEMOS_NOT_BUILT })
  },
}

export const DEMOS_ROUTES: readonly PlatformRoute[] = [demosList]
