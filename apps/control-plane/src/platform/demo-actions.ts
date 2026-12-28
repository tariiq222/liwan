import {
  platformDemoActionSchema, platformDemoDropInputSchema, platformDemoExtendInputSchema, type PlatformDemoDropInput, type PlatformDemoExtendInput,
} from '@liwan/commercial-contracts/platform'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import { dropDemo, extendDemo } from '../demo/operator.js'
import type { PlatformRoute } from './routes.js'

const extend: PlatformRoute<PlatformDemoExtendInput> = {
  name: 'demos.extend', method: 'POST', pattern: /^\/v1\/platform\/demos\/(demo-[a-f0-9]{12})\/extend$/,
  capability: 'operations.manage', input: platformDemoExtendInputSchema, target: match => match[1]!,
  async handler({ pool, actor_user_id, match, input }) {
    const action = await extendDemo(pool, { operator: `platform:${actor_user_id}`, platformUserId: actor_user_id, reason: input.reason },
      { slug: match[1]!, hours: input.hours, expectedExpiresAt: input.expected_expires_at })
    return { status: 200, data: platformDemoActionSchema.parse(action) }
  },
}

const drop: PlatformRoute<PlatformDemoDropInput> = {
  name: 'demos.drop', method: 'POST', pattern: /^\/v1\/platform\/demos\/(demo-[a-f0-9]{12})\/drop$/,
  capability: 'operations.manage', input: platformDemoDropInputSchema, target: match => match[1]!,
  async handler({ pool, actor_user_id, match, input }) {
    if (input.confirm_slug !== match[1]) throw new CommercialHttpError('confirmation_mismatch', 422, 'confirm_slug')
    const action = await dropDemo(pool, { operator: `platform:${actor_user_id}`, platformUserId: actor_user_id, reason: input.reason },
      { slug: match[1]!, clearCooldown: input.clear_cooldown })
    return { status: 200, data: platformDemoActionSchema.parse(action) }
  },
}

export const DEMO_ACTION_ROUTES: readonly PlatformRoute[] = [extend, drop]
