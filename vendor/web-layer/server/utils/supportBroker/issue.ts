import { getHeader, setResponseHeader, setResponseStatus, type H3Event } from 'h3'
import type { SupportRuntime } from './runtime'
import { readPrivateJson } from './socket'
import { validSession } from './transport'
import { denied } from './schema'

function sessionCookie(header: string): string {
  const pairs = header.split(';').map(pair => pair.trim())
    .filter(pair => pair.split('=')[0]!.replace(/[^\w-]/g, '') === 'session_id')
  const value = pairs.length === 1 && pairs[0]!.startsWith('session_id=') ? pairs[0]!.slice('session_id='.length) : ''
  if (!validSession(value)) denied()
  return value
}
export async function handleSupportIssue(event: H3Event, runtime: Pick<SupportRuntime, 'broker' | 'browserOrigin'> | null) {
  setResponseHeader(event, 'cache-control', 'no-store')
  if (!runtime) { setResponseStatus(event, 404); return { code: 'not_found' } }
  try {
    if (event.method !== 'POST' || getHeader(event, 'origin') !== runtime.browserOrigin
      || (getHeader(event, 'sec-fetch-site') && getHeader(event, 'sec-fetch-site') !== 'same-origin')) denied()
    const session = sessionCookie(getHeader(event, 'cookie') ?? '')
    return await runtime.broker.issue(session, await readPrivateJson(event.node.req))
  } catch { setResponseStatus(event, 403); return { code: 'support_denied' } }
}
