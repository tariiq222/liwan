import { describe, expect, it, vi } from 'vitest'

const config = vi.hoisted(() => ({ value: {} as Record<string, string> }))
vi.mock('nitropack/runtime', () => ({ useRuntimeConfig: () => config.value }))

describe('server/api/platform-center/[...path].ts', () => {
  it('hands the event and the runtime config to the gate: unset config answers 404', async () => {
    const { createApp, toNodeListener } = await import('h3')
    const http = await import('node:http')
    const handler = (await import('../server/api/platform-center/[...path]')).default
    const app = createApp()
    app.use('/api/platform-center', handler)
    const server = http.createServer(toNodeListener(app))
    await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
    try {
      const port = (server.address() as { port: number }).port
      const answer = await fetch(`http://127.0.0.1:${port}/api/platform-center/health`, { headers: { cookie: 'session_id=x' } })
      expect(answer.status).toBe(404)
      expect(answer.headers.get('cache-control')).toBe('no-store')
    } finally {
      await new Promise<void>(resolve => server.close(() => resolve()))
    }
  })
})
