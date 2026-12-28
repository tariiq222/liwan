import { createServer, type Server, type ServerResponse } from 'node:http'
import { fileURLToPath } from 'node:url'
import { build } from 'esbuild'
import { test, expect } from '@playwright/test'

let server: Server
let origin: string
let bundle: string
const requests = new Map<string, number>()
const delayed = new Map<string, ServerResponse>()

const grant = {
  wsUrl: 'wss://fake.invalid/ws', extension: '1001', authUsername: 'fake-user',
  password: 'fake-session', expiresInSeconds: 60, iceServers: [],
}

// This harness is its own server: the app's Origin header from the shared config makes Chromium refuse its script request.
test.use({ extraHTTPHeaders: {} })

test.beforeAll(async () => {
  const phonePath = fileURLToPath(new URL('../app/composables/useSoftphone.ts', import.meta.url))
  const result = await build({
    stdin: {
      resolveDir: fileURLToPath(new URL('..', import.meta.url)),
      contents: `
        import { useSoftphone } from ${JSON.stringify(phonePath)}
        class Emitter {
          handlers = new Map()
          on(name, fn) { const handlers = this.handlers.get(name) || []; handlers.push(fn); this.handlers.set(name, handlers) }
          emit(name, data) { for (const fn of this.handlers.get(name) || []) fn(data) }
        }
        class UA extends Emitter {
          start() { this.registered = true; this.emit('registered') }
          stop() { this.registered = false }
          isRegistered() { return this.registered }
          call() {
            window.fakeCalls += 1
            const session = new Emitter()
            session.terminate = () => session.emit('ended')
            this.emit('newRTCSession', { originator: 'local', session })
            return session
          }
        }
        window.startPhone = async (userId, companyId = 1) => {
          window.fakeCalls = 0
          const scope = userId + ':' + companyId
          window.phone = useSoftphone({
            identity: { userId, companyId },
            heartbeatMs: 40,
            ringtone: { start() {}, stop() {} },
            loadLibrary: async () => ({ WebSocketInterface: class {}, UA }),
            $api: async (_path, options) => {
              const response = await fetch('/session?scope=' + scope, { method: options.method, signal: options.signal })
              return response.json()
            },
          })
          await window.phone.register()
        }
      `,
    },
    bundle: true, write: false, format: 'iife', platform: 'browser', external: ['jssip'],
  })
  bundle = result.outputFiles[0]!.text
  server = createServer((req, res) => {
    if (req.url === '/bundle.js') {
      res.setHeader('Content-Type', 'text/javascript')
      res.end(bundle)
      return
    }
    if (req.url?.startsWith('/session?')) {
      const scope = new URL(req.url, 'http://localhost').searchParams.get('scope')!
      const count = (requests.get(scope) ?? 0) + 1
      requests.set(scope, count)
      res.setHeader('Content-Type', 'application/json')
      if (scope === '99:1' && count === 1) delayed.set(scope, res)
      else res.end(JSON.stringify(grant))
      return
    }
    res.setHeader('Content-Type', 'text/html')
    res.end('<!doctype html><title>Local phone ownership harness</title><script src="/bundle.js"></script>')
  })
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  const address = server.address()
  if (!address || typeof address === 'string') throw new Error('Missing local test server address')
  origin = `http://127.0.0.1:${address.port}`
})

test.afterAll(async () => {
  for (const response of delayed.values()) response.end(JSON.stringify(grant))
  await new Promise<void>((resolve, reject) => server.close(error => error ? reject(error) : resolve()))
})

test('one registration for simultaneous tabs; commands, close failover and identity isolation', async ({ context }) => {
  const a = await context.newPage()
  const b = await context.newPage()
  await Promise.all([a.goto(origin), b.goto(origin)])
  await Promise.all([
    a.evaluate(() => (window as any).startPhone(7)),
    b.evaluate(() => (window as any).startPhone(7)),
  ])
  expect(requests.get('7:1')).toBe(1)
  const leader = await a.evaluate(() => (window as any).phone.state.isLeader) ? a : b
  const follower = leader === a ? b : a
  await expect.poll(() => follower.evaluate(() => (window as any).phone.state.phase)).toBe('registered')
  await follower.evaluate(() => (window as any).phone.call('1002'))
  await expect.poll(() => leader.evaluate(() => (window as any).fakeCalls)).toBe(1)
  await follower.evaluate(() => (window as any).phone.hangUp())
  await expect.poll(() => leader.evaluate(() => (window as any).phone.state.phase)).toBe('registered')
  await leader.close()
  await expect.poll(() => follower.evaluate(() => (window as any).phone.state.isLeader)).toBe(true)
  await expect.poll(() => requests.get('7:1')).toBe(2)

  const otherUser = await context.newPage()
  await otherUser.goto(origin)
  await otherUser.evaluate(() => (window as any).startPhone(8))
  expect(await otherUser.evaluate(() => (window as any).phone.state.isLeader)).toBe(true)
  expect(requests.get('8:1')).toBe(1)
  const otherCompany = await context.newPage()
  await otherCompany.goto(origin)
  await otherCompany.evaluate(() => (window as any).startPhone(7, 2))
  expect(await otherCompany.evaluate(() => (window as any).phone.state.isLeader)).toBe(true)
  expect(requests.get('7:2')).toBe(1)
  expect(requests.get('7:1')).toBe(2)
})

test('closing leader while its first registration is pending lets the follower register', async ({ context }) => {
  const a = await context.newPage()
  const b = await context.newPage()
  await Promise.all([a.goto(origin), b.goto(origin)])
  const starting = a.evaluate(() => (window as any).startPhone(99)).catch(() => {})
  await expect.poll(() => requests.get('99:1')).toBe(1)
  await b.evaluate(() => (window as any).startPhone(99))
  expect(requests.get('99:1')).toBe(1)
  await a.close()
  await starting
  await expect.poll(() => b.evaluate(() => (window as any).phone.state.phase)).toBe('registered')
  expect(await b.evaluate(() => (window as any).phone.state.isLeader)).toBe(true)
  expect(requests.get('99:1')).toBe(2)
  delayed.get('99:1')?.end(JSON.stringify(grant))
})

test('a frozen leader is replaced and steps down when it wakes', async ({ context }) => {
  const a = await context.newPage()
  const b = await context.newPage()
  await Promise.all([a.goto(origin), b.goto(origin)])
  await a.evaluate(() => (window as any).startPhone(55))
  await b.evaluate(() => (window as any).startPhone(55))
  expect(await a.evaluate(() => (window as any).phone.state.isLeader)).toBe(true)

  const frozen = a.evaluate(() => {
    const until = Date.now() + 4_000
    while (Date.now() < until);
  })
  await expect.poll(() => b.evaluate(() => (window as any).phone.state.isLeader)).toBe(true)
  await expect.poll(() => b.evaluate(() => (window as any).phone.state.phase)).toBe('registered')
  await frozen
  await expect.poll(() => a.evaluate(() => (window as any).phone.state.isLeader)).toBe(false)
  expect(await b.evaluate(() => (window as any).phone.state.isLeader)).toBe(true)
  expect(requests.get('55:1')).toBe(2)
})

test('without Web Locks, simultaneous tabs elect one leader over the channel and fail over on close', async ({ context }) => {
  await context.addInitScript(() => {
    Object.defineProperty(navigator, 'locks', { configurable: true, value: undefined })
  })
  const a = await context.newPage()
  const b = await context.newPage()
  await Promise.all([a.goto(origin), b.goto(origin)])
  await Promise.all([
    a.evaluate(() => (window as any).startPhone(101)),
    b.evaluate(() => (window as any).startPhone(101)),
  ])
  expect(requests.get('101:1')).toBe(1)
  const leader = await a.evaluate(() => (window as any).phone.state.isLeader) ? a : b
  const follower = leader === a ? b : a
  expect(await follower.evaluate(() => (window as any).phone.state.isLeader)).toBe(false)
  await expect.poll(() => follower.evaluate(() => (window as any).phone.state.phase)).toBe('registered')

  await leader.close()
  await expect.poll(() => follower.evaluate(() => (window as any).phone.state.isLeader)).toBe(true)
  await expect.poll(() => follower.evaluate(() => (window as any).phone.state.phase)).toBe('registered')
  expect(requests.get('101:1')).toBe(2)
})
