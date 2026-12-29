import { describe, expect, it } from 'vitest'
import { createSupportLaunch, supportLaunchAllowed, supportEntryAction, submitSupportEntry, type SupportLaunchContext } from '../app/utils/supportLaunch'

const workspace = '11111111-2222-4333-8444-555555555555'
const ticket = { token: 'private.ticket.value', host: 'customer.example.com' }
function setup() {
  let context: SupportLaunchContext = { workspaceId: workspace, hydrated: true, canRead: true, canEnter: true }
  const requests: unknown[] = []
  const submissions: unknown[] = []
  const phases: string[] = []
  let answer: (value: unknown) => void = () => {}
  const launch = createSupportLaunch({
    context: () => context,
    issue: async body => { requests.push(body); return new Promise(resolve => { answer = resolve }) },
    submit: value => { submissions.push(value) },
    phase: phase => { phases.push(phase) },
  })
  return { launch, requests, submissions, phases, setContext: (value: Partial<SupportLaunchContext>) => { context = { ...context, ...value } }, answer: (value: unknown) => answer(value) }
}
describe('support launch', () => {
  it('requires a UUID, hydration and both local capabilities', () => {
    const base: SupportLaunchContext = { workspaceId: workspace, hydrated: true, canRead: true, canEnter: true }
    expect(supportLaunchAllowed(base)).toBe(true)
    for (const value of [{ workspaceId: '42' }, { hydrated: false }, { canRead: false }, { canEnter: false }]) expect(supportLaunchAllowed({ ...base, ...value })).toBe(false)
  })
  it('issues only workspace and trimmed reason, then transfers once', async () => {
    const s = setup()
    const pending = s.launch.start('  investigate invoice  ')
    await s.launch.start('another reason')
    expect(s.requests).toEqual([{ workspace_id: workspace, reason: 'investigate invoice' }])
    s.answer(ticket)
    await pending
    await s.launch.start('another reason')
    expect(s.submissions).toEqual([ticket])
    expect(s.phases).toEqual(['issuing', 'transferring'])
  })
  it('rejects missing, excessive and control-character reasons before issuing', async () => {
    const s = setup()
    for (const reason of ['', '  ', 'x'.repeat(501), 'hello\nworld']) await s.launch.start(reason)
    expect(s.requests).toEqual([])
  })
  it('rejects submission before hydration or without either capability', async () => {
    for (const value of [{ hydrated: false }, { canRead: false }, { canEnter: false }]) {
      const s = setup(); s.setContext(value)
      await s.launch.start('investigate')
      expect(s.requests).toEqual([])
    }
  })
  it('drops tickets after route/authorization context changes or disposal', async () => {
    for (const change of ['route', 'grant', 'dispose', 'invalidate']) {
      const s = setup(); const pending = s.launch.start('investigate')
      if (change === 'route') s.setContext({ workspaceId: 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee' })
      if (change === 'grant') s.setContext({ canEnter: false })
      if (change === 'dispose') s.launch.dispose()
      if (change === 'invalidate') s.launch.invalidate()
      s.answer(ticket); await pending
      expect(s.submissions).toEqual([])
    }
  })
  it('does not transfer malformed responses and exposes only a generic phase', async () => {
    const s = setup(); const pending = s.launch.start('investigate')
    s.answer({ token: 'secret', host: 'evil.example/path' }); await pending
    expect(s.submissions).toEqual([])
    expect(s.phases).toEqual(['issuing', 'failed'])
  })
  it('permits retry after a failed issue request without retaining its error', async () => {
    const phases: string[] = []
    let calls = 0
    const launch = createSupportLaunch({ context: () => ({ workspaceId: workspace, hydrated: true, canRead: true, canEnter: true }), issue: async () => { calls++; throw new Error('private failure') }, submit: () => {}, phase: value => phases.push(value) })
    await launch.start('investigate'); await launch.start('retry')
    expect(calls).toBe(2)
    expect(phases).toEqual(['issuing', 'failed', 'issuing', 'failed'])
  })
})
describe('support ticket browser transfer', () => {
  it('accepts only strict DNS hosts', () => {
    expect(supportEntryAction('tenant.example.com')).toBe('https://tenant.example.com/api/auth/support/enter')
    for (const host of ['https://tenant.example.com', 'tenant.example.com:443', 'tenant.example.com/path', 'tenant.example.com?x=1', 'localhost', '127.0.0.1', 'TENANT.example.com', '-bad.example.com', 'tenant..com', 'tenant.example.com.']) expect(() => supportEntryAction(host)).toThrow()
  })
  it('submits the token only in an ephemeral urlencoded same-window POST form', () => {
    const appended: any[] = []
    const fields: any[] = []
    let submitted = false; let removed = false
    const form: any = { append: (field: unknown) => fields.push(field), submit: () => { submitted = true }, remove: () => { removed = true } }
    const fakeDocument: any = { createElement: (tag: string) => tag === 'form' ? form : {}, body: { append: (value: unknown) => appended.push(value) } }
    submitSupportEntry(ticket, fakeDocument)
    expect(appended).toEqual([form])
    expect(form.action).toBe('https://customer.example.com/api/auth/support/enter')
    expect(form.method).toBe('POST'); expect(form.enctype).toBe('application/x-www-form-urlencoded'); expect(form.target).toBe('_self')
    expect(fields).toEqual([{ type: 'hidden', name: 'token', value: ticket.token }])
    expect(submitted).toBe(true); expect(removed).toBe(true)
  })
})
