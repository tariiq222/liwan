import http from 'node:http'
import { chmod, lstat, realpath } from 'node:fs/promises'
import { dirname, isAbsolute, resolve } from 'node:path'
import { SupportBroker } from './broker'
import { denied } from './schema'

export async function readPrivateJson(req: http.IncomingMessage, maxBytes = 2048): Promise<unknown> {
  if (req.headers['content-type']?.split(';')[0]?.trim() !== 'application/json') denied()
  const chunks: Buffer[] = []
  let bytes = 0
  for await (const chunk of req) {
    bytes += chunk.length
    if (bytes > maxBytes) denied()
    chunks.push(Buffer.from(chunk))
  }
  try { return JSON.parse(Buffer.concat(chunks).toString('utf8')) } catch { return denied() }
}

/** The operator provisions an owner-only directory shared only with the Odoo process running as the same UID. */
export async function listenSupportSocket(path: string, broker: SupportBroker) {
  if (!isAbsolute(path) || path.length > 100 || resolve(path) !== path) denied()
  const parent = dirname(path)
  const directory = await lstat(parent)
  if (!directory.isDirectory() || directory.uid !== process.geteuid?.() || (directory.mode & 0o777) !== 0o700 || await realpath(parent) !== parent) denied()
  try { await lstat(path); return denied() } catch (error) { if ((error as NodeJS.ErrnoException).code !== 'ENOENT') return denied() }
  const server = http.createServer(async (req, res) => {
    res.setHeader('cache-control', 'no-store')
    res.setHeader('content-type', 'application/json')
    try {
      if (req.method !== 'POST' || req.url !== '/check') denied()
      const answer = await broker.check(await readPrivateJson(req))
      res.end(JSON.stringify(answer))
    } catch {
      res.statusCode = 403; res.end('{"code":"support_denied"}')
    }
  })
  server.maxConnections = 64
  server.requestTimeout = 1800
  server.headersTimeout = 1800
  server.timeout = 1800
  server.keepAliveTimeout = 1
  let closed = false
  try {
    await new Promise<void>((accept, reject) => { server.once('error', reject); server.listen(path, () => { server.off('error', reject); accept() }) })
    await chmod(path, 0o600)
  } catch {
    broker.close()
    if (server.listening) server.close()
    return denied()
  }
  return {
    async close() {
      if (closed) return
      closed = true; broker.close()
      await new Promise<void>(accept => { server.close(() => accept()); server.closeAllConnections() })
    },
  }
}
