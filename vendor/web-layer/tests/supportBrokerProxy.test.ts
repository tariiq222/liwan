import { afterEach, expect, it } from 'vitest'
import { verifyPlatformRequest } from '@liwan/commercial-contracts/platform/server'
import { startProxiedOrigin } from '~~/server/utils/__tests__/egressFixture'
import { makeSupportTransport } from '../server/utils/supportBroker/transport'
const cleanup: (() => Promise<void>)[] = []
afterEach(async () => { for (const stop of cleanup.splice(0).reverse()) await stop() })
it('uses configured CONNECT egress for signed CP calls and never falls back when the proxy refuses', async () => {
  const seen: { path: string; raw: string; cookie?: string; actor: unknown }[] = []
  const issuer = 'vendor', key = 'k'.repeat(32), host = 'support-cp.invalid'
  const fixture = await startProxiedOrigin(host, async (req, res) => {
    let raw = ''; for await (const chunk of req) raw += chunk
    seen.push({ path: req.url!, raw, cookie: req.headers.cookie, actor: verifyPlatformRequest({ method: 'POST', path: req.url!, raw, headers: req.headers, issuer, key })?.envelope })
    res.end('{"ok":true}')
  }); cleanup.push(() => fixture.stop())
  const transport = makeSupportTransport({ vendorSourceUrl: 'https://vendor.test', controlUrl: `https://${host}`, issuer, key, proxyUrl: fixture.proxyUrl })
  const actor = { actor_user_id: 42, actor_subject: '44444444-4444-4444-8444-444444444444', employee_name: 'Sara', staff_grant: 'a'.repeat(64) }
  const path = '/v1/platform/workspaces/11111111-1111-4111-8111-111111111111/support/check'
  const input = { entry_id: '22222222-2222-4222-8222-222222222222', grant_id: '33333333-3333-4333-8333-333333333333', staff_grant: actor.staff_grant }
  expect(await transport.control(path, actor, input)).toEqual({ ok: true })
  expect(fixture.tunnels.map(t => t.target)).toEqual([`${host}:443`])
  expect(seen[0]!.actor).toEqual({ actor_user_id: 42, actor_subject: actor.actor_subject, input }); expect(seen[0]!.cookie).toBeUndefined()
  expect(JSON.stringify(fixture.tunnels[0]!.headers)).not.toContain('x-liwan-signature')
  fixture.state.denies = true
  await expect(transport.control(path, actor, input)).rejects.toThrow('support_denied')
  expect(seen).toHaveLength(1); expect(fixture.tunnels).toHaveLength(2)
})
