import { execFileSync } from 'node:child_process'
import http from 'node:http'
import https from 'node:https'
import net from 'node:net'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import tls from 'node:tls'

/** A TLS service named `host` that only the forward proxy beside it can reach; `host` resolves nowhere else. */
export async function startProxiedOrigin(host: string, handler: http.RequestListener) {
  const tunnels: { target: string; headers: http.IncomingHttpHeaders }[] = []
  const state = { denies: false }
  const sockets = new Set<net.Socket>()
  const trusted = tls.getCACertificates('default')
  const dir = mkdtempSync(join(tmpdir(), 'egress-origin-'))
  const key = join(dir, 'origin.key')
  const cert = join(dir, 'origin.crt')
  execFileSync('openssl', ['req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1', '-keyout', key, '-out', cert, '-subj', `/CN=${host}`, '-addext', `subjectAltName=DNS:${host}`], { stdio: 'ignore' })
  // The test's own authority, trusted by this process only; the server code verifies the service as in production.
  tls.setDefaultCACertificates([...trusted, readFileSync(cert, 'utf8')])
  const origin = https.createServer({ key: readFileSync(key), cert: readFileSync(cert) }, handler)
  const proxy = http.createServer()
  const port = (server: net.Server) => (server.address() as net.AddressInfo).port
  proxy.on('connect', (req, client: net.Socket) => {
    tunnels.push({ target: req.url!, headers: req.headers })
    if (state.denies) return client.end('HTTP/1.1 403 Forbidden\r\n\r\n')
    const upstream = net.connect(port(origin), '127.0.0.1', () => {
      client.write('HTTP/1.1 200 Connection Established\r\n\r\n')
      upstream.pipe(client).pipe(upstream)
    })
    for (const socket of [client, upstream]) sockets.add(socket.on('error', () => { client.destroy(); upstream.destroy() }))
  })
  await Promise.all([origin, proxy].map(server => new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))))
  return {
    tunnels, state, proxyUrl: `http://127.0.0.1:${port(proxy)}`,
    async stop() {
      tls.setDefaultCACertificates(trusted)
      for (const socket of sockets) socket.destroy()
      await Promise.all([origin, proxy].map(server => new Promise<void>(resolve => server.close(() => resolve()))))
      rmSync(dir, { recursive: true, force: true })
    },
  }
}
