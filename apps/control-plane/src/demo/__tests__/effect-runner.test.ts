import { mkdtemp, rm } from 'node:fs/promises'
import { createServer, type Server, type Socket } from 'node:net'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import type { Config } from '../../config.js'
import { createDemoEffects, DemoEffectFailure, type DemoEffectOptions } from '../effect-runner.js'

const DATABASE = 'liwan_demo_0123456789ab'
const EXPIRES_AT = '2026-12-24T09:00:00.000000Z'
const CLONE = { database: DATABASE, host: 'demo-0123456789ab.example.test', expiresAt: EXPIRES_AT, login: 'visitor@mail.example.test', adminName: 'Sara', companyName: 'Visitor Co' }
const SECRETS = { password: 'synthetic-password', device_token: 'synthetic-device' }
const CLONED = { database: DATABASE, host: CLONE.host, expires_at: EXPIRES_AT, login: CLONE.login, ...SECRETS }

// A gate on a real unix socket: it reads the two request lines and answers with the lines of the test.
describe('demo effect runner', () => {
  let directory: string, server: Server, requests: unknown[], answer: (socket: Socket) => void
  beforeAll(async () => {
    directory = await mkdtemp(join(tmpdir(), 'liwan-demo-effect-'))
    server = createServer(socket => {
      let received = ''
      socket.on('error', () => {})
      socket.on('data', chunk => {
        received += String(chunk)
        const lines = received.split('\n')
        if (lines.length !== 3) return
        requests = lines.slice(0, 2).map(line => JSON.parse(line) as unknown)
        answer(socket)
      })
    })
    await new Promise<void>(resolve => { server.listen(join(directory, 'gate.sock'), resolve) })
  })
  beforeEach(() => { requests = [] })
  afterAll(async () => { await new Promise(resolve => server.close(resolve)); await rm(directory, { recursive: true }) })

  const effects = (options: Partial<DemoEffectOptions> = {}) => createDemoEffects({ config: { effectSocket: join(directory, 'gate.sock') } as Config, signal: new AbortController().signal, ...options })
  const lines = (...messages: unknown[]) => { answer = socket => { socket.end(messages.map(message => (typeof message === 'string' ? message : JSON.stringify(message)) + '\n').join('')) } }
  /** The failure as a caller and a log would see it. */
  async function failureOf(run: Promise<unknown>): Promise<{ code: string; ended: boolean }> {
    const error = await run.then(() => { throw new Error('the effect succeeded') }, (reason: unknown) => reason)
    if (!(error instanceof DemoEffectFailure)) throw error
    const everything = `${error.stack} ${JSON.stringify(error)} ${String(error.cause)}`
    for (const secret of Object.values(SECRETS)) expect(everything).not.toContain(secret)
    return { code: error.code, ended: error.ended }
  }

  it('sends each action as the gate expects it and reads its answer past any number of progress lines', async () => {
    const progress = '{"progress":true}'
    lines(progress, progress, { result: CLONED }, { exit: 0 })
    expect(await effects().clone(CLONE)).toEqual({ login: CLONE.login, password: SECRETS.password, deviceToken: SECRETS.device_token })
    expect(requests).toEqual([{ effect: 'demo_effect' }, { action: 'clone', database: DATABASE, host: CLONE.host, expires_at: EXPIRES_AT, login: CLONE.login, admin_name: 'Sara', company_name: 'Visitor Co' }])

    lines({ result: { database: DATABASE, login: 'visitor', ...SECRETS } }, progress, { exit: 0 })
    expect(await effects().rotate(DATABASE)).toMatchObject({ login: 'visitor' })
    expect(requests[1]).toEqual({ action: 'rotate_credentials', database: DATABASE })

    lines({ result: { database: DATABASE, expires_at: EXPIRES_AT } }, { exit: 0 })
    await effects().extend(DATABASE, EXPIRES_AT)
    expect(requests[1]).toEqual({ action: 'extend', database: DATABASE, expires_at: EXPIRES_AT })

    for (const state of ['absent', 'dropped']) {
      lines({ result: { database: DATABASE, dropped: true, database_state: state } }, { exit: 0 })
      await effects().drop(DATABASE)
    }
    expect(requests[1]).toEqual({ action: 'drop', database: DATABASE })
  })

  it('passes on a code of the effect and hides any other', async () => {
    lines({ error_code: 'demo_database_missing' }, { exit: 1 })
    expect(await failureOf(effects().rotate(DATABASE))).toEqual({ code: 'demo_database_missing', ended: true })
    lines({ error_code: SECRETS.password }, { exit: 1 })
    expect(await failureOf(effects().rotate(DATABASE))).toEqual({ code: 'script_failed', ended: true })
  })

  it.each([
    ['two results', [{ result: CLONED }, { result: CLONED }, { exit: 0 }]],
    ['a result after a refusal', [{ error_code: 'runtime_busy' }, { result: CLONED }, { exit: 0 }]],
    ['no result', [{ exit: 0 }]],
    ['a result with a failing exit', [{ result: CLONED }, { exit: 1 }]],
    ['the answer of another database', [{ result: { ...CLONED, database: 'liwan_demo_ffffffffffff' } }, { exit: 0 }]],
    ['another host', [{ result: { ...CLONED, host: 'demo-ffffffffffff.example.test' } }, { exit: 0 }]],
    ['another expiry', [{ result: { ...CLONED, expires_at: '2026-12-25T09:00:00Z' } }, { exit: 0 }]],
    ['another login', [{ result: { ...CLONED, login: 'someone@else.example.test' } }, { exit: 0 }]],
    ['an unknown field', [{ result: { ...CLONED, extra: 1 } }, { exit: 0 }]],
    ['an empty password', [{ result: { ...CLONED, password: '' } }, { exit: 0 }]],
    ['a line that is not JSON', [`{"result": ${SECRETS.password}`, { exit: 0 }]],
  ])('fails on %s', async (_name, messages) => {
    lines(...messages)
    expect(await failureOf(effects().clone(CLONE))).toEqual({ code: 'script_failed', ended: true })
  })

  it('says that the effect may still run when the stream ends without an exit', async () => {
    lines({ result: CLONED })
    expect(await failureOf(effects().clone(CLONE))).toEqual({ code: 'effect_interrupted', ended: false })
    answer = socket => { socket.destroy() }
    expect(await failureOf(effects().drop(DATABASE))).toEqual({ code: 'effect_interrupted', ended: false })
  })

  it('stops an effect that takes too long, or whose worker is stopping, by ending the stream', async () => {
    let hungUp: Promise<void> = Promise.resolve()
    const silent = () => { answer = socket => { hungUp = new Promise(resolve => { socket.on('close', () => resolve()) }) } }
    silent()
    expect(await failureOf(effects({ timeoutMs: 50 }).clone(CLONE))).toEqual({ code: 'effect_timeout', ended: false })
    await hungUp

    const stopping = new AbortController()
    silent()
    const running = failureOf(effects({ signal: stopping.signal }).clone(CLONE))
    await new Promise(resolve => setTimeout(resolve, 50))
    stopping.abort()
    expect(await running).toEqual({ code: 'authority_lost', ended: false })
    await hungUp

    requests = []
    expect(await failureOf(effects({ signal: stopping.signal }).clone(CLONE))).toEqual({ code: 'authority_lost', ended: true })
    expect(requests).toEqual([])
  })
})
