import { afterEach, expect, it, vi } from 'vitest'

const f = vi.hoisted(() => ({ query: vi.fn(), end: vi.fn(), app: vi.fn() }))
vi.mock('../db.js', async original => ({ ...await original<typeof import('../db.js')>(),
  createPool: () => ({ query: f.query, end: f.end }), requireServingDatabase: async () => {},
}))
vi.mock('../config.js', () => ({ getConfig: () => ({ port: 0, host: '127.0.0.1', installationId: 'fixture', key: 'x'.repeat(40) }) }))
vi.mock('../ai-provider/sync.js', () => ({ syncProviderFile: async () => {} }))
vi.mock('../http.js', async original => {
  const { createApp } = await original<typeof import('../http.js')>()
  return { createApp: (...args: Parameters<typeof createApp>) => { const app = createApp(...args); f.app(app); return app } }
})

afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks() })

it('stops HTTP nonce pruning on signal, even while the HTTP close is still draining', async () => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  vi.spyOn(console, 'error').mockImplementation(() => {})
  f.query.mockResolvedValue({ rowCount: 0, rows: [] })
  const once = process.once.bind(process)
  let term: (() => void) | undefined
  vi.spyOn(process, 'once').mockImplementation((event, handler) => {
    if (event === 'SIGTERM') { term = handler; return process }
    if (event === 'SIGINT') return process
    return once(event, handler)
  })
  let ended!: () => void
  const ending = new Promise<void>(resolve => { ended = resolve })
  f.end.mockImplementation(async () => {
    // A late timer would immediately query the pool, while end() is still running.
    await vi.advanceTimersByTimeAsync(120_000)
    ended()
  })
  await import('../main.js')
  const server = f.app.mock.calls[0][0]
  const close = server.close.bind(server)
  let finishClose!: () => void
  vi.spyOn(server, 'close').mockImplementation(callback => {
    finishClose = () => close(callback)
    return server
  })
  try {
    await vi.waitFor(() => expect(server.listening).toBe(true))
    const sweeps = () => f.query.mock.calls.filter(([sql]) => String(sql).includes('DELETE FROM service_nonces'))
    await vi.advanceTimersByTimeAsync(60_000)
    expect(sweeps()).toHaveLength(1)
    expect(term).toBeDefined()
    term!()
    await vi.advanceTimersByTimeAsync(120_000)
    expect(f.end).not.toHaveBeenCalled()
    expect(sweeps()).toHaveLength(1)
    finishClose()
    await ending
    expect(server.listening).toBe(false)
    expect(sweeps()).toHaveLength(1)
  } finally { if (server.listening) await new Promise<void>(resolve => close(resolve)) }
})
