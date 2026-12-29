import { platformPageInputSchema, type PlatformPageInput } from '@liwan/commercial-contracts/platform/read'
import { listDemoSessions } from '../../demo/read.js'
import type { PlatformRoute } from '../routes.js'

const demosList: PlatformRoute<PlatformPageInput> = {
  name: 'demos.list',
  method: 'POST',
  pattern: /^\/v1\/platform\/demos$/,
  capability: 'workspaces.read',
  input: platformPageInputSchema,
  target: () => null,
  async handler({ pool, input }) {
    const demos = await listDemoSessions(pool, input.page)
    return { status: 200, data: { ...demos, items: demos.items.map(({ cleanup: _cleanup, ...demo }) => demo) } }
  },
}

export const DEMOS_ROUTES: readonly PlatformRoute[] = [demosList]
