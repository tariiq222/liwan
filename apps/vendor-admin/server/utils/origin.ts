import { getHeader, getMethod, type H3Event } from 'h3'
import { bffConfig } from './config'
import { bffFail } from './errors'

/** Every non-GET request must be same-origin from this app's own origin, carrying JSON (or, for the one file upload, a type the caller names). */
export function assertSameOrigin(event: H3Event, mediaTypes: readonly string[] = ['application/json']): void {
  const method = getMethod(event).toUpperCase()
  if (method === 'GET' || method === 'HEAD') return
  const { adminOrigin } = bffConfig(event)
  const contentType = getHeader(event, 'content-type')?.split(';', 1)[0]?.trim().toLowerCase()
  if (!contentType || !mediaTypes.includes(contentType)) bffFail(415, 'unsupported_media_type')
  const site = getHeader(event, 'sec-fetch-site')
  if (site && site !== 'same-origin' && site !== 'none') bffFail(403, 'cross_site_request')
  if (getHeader(event, 'origin') !== adminOrigin.origin) bffFail(403, 'cross_site_request')
}
