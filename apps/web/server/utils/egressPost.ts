import { Agent, request as httpsRequest, type AgentOptions } from 'node:https'

export type EgressReply = { status: number; body: string }
export type EgressPost = {
  headers: Record<string, string>
  payload: string
  timeoutMs: number
  maxAnswerBytes: number
  /** The stack's forward proxy, the web tier's only way to another host (deploy/stack/compose.yml); empty connects directly. */
  proxyUrl?: string
}

/** One POST from this server to a configured service. It follows no redirect, and rejects past the deadline or the answer's size limit. */
export function egressPost(url: URL, post: EgressPost): Promise<EgressReply> {
  // The proxy tunnels TLS only; a plain-http loopback service is reached directly.
  return post.proxyUrl && url.protocol === 'https:' ? postThroughProxy(url, post.proxyUrl, post) : postDirect(url, post)
}

async function boundedText(chunks: AsyncIterable<Uint8Array>, maxBytes: number): Promise<string> {
  const held: Uint8Array[] = []
  let bytes = 0
  for await (const chunk of chunks) {
    bytes += chunk.byteLength
    if (bytes > maxBytes) throw Error('answer_too_large')
    held.push(chunk)
  }
  return Buffer.concat(held).toString('utf8')
}

async function postDirect(url: URL, { headers, payload, timeoutMs, maxAnswerBytes }: EgressPost): Promise<EgressReply> {
  const response = await fetch(url, { method: 'POST', headers, body: payload, redirect: 'error', signal: AbortSignal.timeout(timeoutMs) })
  // A Node web stream iterates; the DOM type of `body` does not say so.
  return { status: response.status, body: response.body ? await boundedText(response.body as unknown as AsyncIterable<Uint8Array>, maxAnswerBytes) : '' }
}

/** A CONNECT tunnel through the allow-listed forward proxy, so TLS stays end to end with the service. `node:https` follows
 * no redirect. */
async function postThroughProxy(url: URL, proxyUrl: string, { headers, payload, timeoutMs, maxAnswerBytes }: EgressPost): Promise<EgressReply> {
  // `proxyEnv` (Node 24.5+, apps/web/Dockerfile) is not in the installed Node type definitions.
  const options: AgentOptions & { proxyEnv: { HTTPS_PROXY: string } } = { proxyEnv: { HTTPS_PROXY: proxyUrl } }
  const agent = new Agent(options)
  let deadline: ReturnType<typeof setTimeout> | undefined
  return new Promise<EgressReply>((resolve, reject) => {
    // `timeout` bounds the CONNECT exchange, which destroying the request does not reach; the timer bounds the whole attempt.
    const request = httpsRequest(url, { method: 'POST', agent, headers: { ...headers, 'Content-Length': String(Buffer.byteLength(payload)) }, timeout: timeoutMs }, (response) => {
      boundedText(response, maxAnswerBytes).then(body => resolve({ status: response.statusCode ?? 0, body }), reject)
    })
    request.on('error', reject)
    deadline = setTimeout(() => {
      reject(Object.assign(new Error('egress deadline'), { name: 'TimeoutError' }))
      request.destroy()
    }, timeoutMs)
    request.end(payload)
  }).finally(() => {
    clearTimeout(deadline)
    agent.destroy()
  })
}
