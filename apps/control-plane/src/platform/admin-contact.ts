import type { Pool } from 'pg'
import {
  platformAdminLoginChangeInputSchema, platformAdminLoginChangeSchema, platformAdminLoginPreviewInputSchema, platformAdminLoginPreviewSchema,
  platformInvitationResendInputSchema, platformInvitationResendSchema,
  type PlatformAdminLoginChangeInput, type PlatformAdminLoginPreviewInput, type PlatformInvitationResendInput,
} from '@liwan/commercial-contracts/platform'
import { changeAdminLogin, previewAdminLogin } from '../commercial/admin-login.js'
import { resendInvitation } from '../commercial/invitation-http.js'
import { DEFAULT_INVITATION_TTL_SECONDS } from '../commercial/invitations.js'
import { CommercialHttpError } from '../commercial/lifecycle.js'
import { onSharedRuntime } from '../entitlements/vendor-suspension.js'
import { instantOf, recordAnswer, uuidPath } from './read/common.js'
import type { PlatformRoute } from './routes.js'

/** Refuses a workspace that does not run on the shared runtime; a customer without a workspace is left to the resend's own refusals. */
async function assertNotHostedElsewhere(pool: Pool, customerId: string): Promise<void> {
  const tenant = (await pool.query('SELECT t.hosting_model FROM customers c JOIN tenants t ON t.id=c.tenant_id WHERE c.id=$1', [customerId])).rows[0]
  if (tenant && !onSharedRuntime(tenant.hosting_model)) throw new CommercialHttpError('tenant_hosted_elsewhere', 409)
}

const previewLogin: PlatformRoute<PlatformAdminLoginPreviewInput> = {
  name: 'workspaces.admin_login.preview',
  method: 'POST',
  pattern: new RegExp(`^/v1/platform/workspaces/${uuidPath}/admin-login/preview$`),
  capability: 'workspaces.admin_contact.manage',
  input: platformAdminLoginPreviewInputSchema,
  target: match => match[1]!,
  handler: async ({ pool, match, input }) => recordAnswer(platformAdminLoginPreviewSchema, await previewAdminLogin(pool, match[1]!, input.admin_login)),
}

const changeLogin: PlatformRoute<PlatformAdminLoginChangeInput> = {
  name: 'workspaces.admin_login.change',
  method: 'POST',
  pattern: new RegExp(`^/v1/platform/workspaces/${uuidPath}/admin-login/change$`),
  capability: 'workspaces.admin_contact.manage',
  input: platformAdminLoginChangeInputSchema,
  target: match => match[1]!,
  handler: async ({ pool, actor_user_id, match, input }) => recordAnswer(platformAdminLoginChangeSchema,
    await changeAdminLogin(pool, { customer_id: match[1]!, admin_login: input.admin_login, reason: input.reason, actor: `platform:${actor_user_id}`, client_address: null })),
}

const resend: PlatformRoute<PlatformInvitationResendInput> = {
  name: 'workspaces.invitation.resend',
  method: 'POST',
  pattern: new RegExp(`^/v1/platform/workspaces/${uuidPath}/invitation/resend$`),
  capability: 'workspaces.admin_contact.manage',
  input: platformInvitationResendInputSchema,
  target: match => match[1]!,
  async handler({ pool, actor_user_id, match, input }) {
    const customerId = match[1]!
    await assertNotHostedElsewhere(pool, customerId)
    const invitation = await resendInvitation(pool, { customer_id: customerId, ttl_seconds: DEFAULT_INVITATION_TTL_SECONDS,
      audit: { actor: `platform:${actor_user_id}`, reason: input.reason, metadata: { source: 'platform' } } })
    return { status: 202, data: platformInvitationResendSchema.parse({ invitation_id: invitation.id, expires_at: instantOf(invitation.expires_at), delivery_status: 'queued' }) }
  },
}

export const ADMIN_CONTACT_ROUTES: readonly PlatformRoute[] = [previewLogin, changeLogin, resend]
