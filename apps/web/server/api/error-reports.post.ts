import { errorReportingSettings } from '../utils/errorReporting/settings'
import { MAX_ENVELOPE_BYTES, relayBrowserReport } from '../utils/errorReporting/tunnel'
import { boundedTenantBody, withTenantBody } from '../utils/tenantTransport'

// The same-origin tunnel of the browser's error reports (ERROR_REPORT_PATH). Answers 404 until `NUXT_SENTRY_DSN` is set.
export default defineEventHandler(async (event) => {
  const settings = errorReportingSettings(useRuntimeConfig(event))
  // `context.tenant === null` is the shared public host (tenant-boundary): no tenant there, so none is tagged, not even the configured database.
  const resolved = event.context.tenant as { tenantId?: string } | null | undefined
  const tenant = resolved === null ? '' : resolved?.tenantId
  const contentLength = Number(getHeader(event, 'content-length') ?? 0)
  const { status } = relayBrowserReport({
    settings: tenant === undefined ? settings : { ...settings, tenant },
    secFetchSite: getHeader(event, 'sec-fetch-site'),
    contentLength,
    // A body that declares no length, or one over the limit, is refused without being read. The read itself holds a
    // public body credit, stops at the limit and fails at the buffer deadline, so a slow sender cannot pin it.
    body: contentLength > 0 && contentLength <= MAX_ENVELOPE_BYTES ? await withTenantBody(event, 'public', () => boundedTenantBody(event, MAX_ENVELOPE_BYTES)) : undefined,
  })
  if (status !== 204) throw createError({ statusCode: status })
  setResponseStatus(event, 204)
  return null
})
