import { afterEach, expect, it, vi } from 'vitest'
import { z } from 'zod'
import { verifyPlatformRequest } from '@liwan/commercial-contracts/platform/server'
import { egressPost } from '~~/server/utils/egressPost'
import { callControlPlane } from '../server/utils/platformCenter/client'

// Keep the real signer and verifier; only the outbound network operation is replaced.
vi.mock('~~/server/utils/egressPost', () => ({ egressPost: vi.fn() }))
afterEach(() => { vi.resetAllMocks() })

it('sends the current server principal in a verifiable request under the configured issuer', async () => {
  vi.mocked(egressPost).mockResolvedValue({ status: 200, body: '{"ok":true}' })
  const key = 'platform-service-key-0123456789abcdef-secret'
  const subject = '44444444-4444-4444-8444-444444444444'
  const response = await callControlPlane({ control: new URL('https://control.example.test'), issuer: 'staff-center', key, odooUrl: 'http://odoo:8069' }, {
    path: '/v1/platform/workspaces', actorUserId: 42, actorSubject: subject, input: { page: 1 }, response: z.strictObject({ ok: z.literal(true) }),
  })
  expect(response).toEqual({ ok: true })
  const [target, sent] = vi.mocked(egressPost).mock.calls[0]!
  const verified = verifyPlatformRequest({ method: 'POST', path: target.pathname, raw: sent.payload, headers: sent.headers, issuer: 'staff-center', key })
  expect(verified?.issuer).toBe('staff-center')
  expect(verified?.envelope).toEqual({ actor_user_id: 42, actor_subject: subject, input: { page: 1 } })
  expect(new Headers(sent.headers).get('cookie')).toBeNull()
})
