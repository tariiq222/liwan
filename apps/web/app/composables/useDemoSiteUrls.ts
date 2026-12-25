// What a demo workspace knows about its surroundings. The two addresses of the public site (runtime config) and whether
// this address is a demo workspace (the verified host binding) are known to the server only: they are read there and
// carried to the client, never guessed from `window.location`.

const DEMO_TENANT_ID = /^demo_[a-f0-9]{12}$/

/** An absolute https address, or null: an unset or wrong setting offers no link. */
function httpsUrl(value: unknown): string | null {
  if (typeof value !== 'string' || !URL.canParse(value)) return null
  const url = new URL(value)
  return url.protocol === 'https:' ? url.href : null
}

/** The site's demo page (`siteUrl`) and the page it shows once a demo expired (`expiredUrl`). */
export function useDemoSiteUrls() {
  return useState('liwan:demo-site-urls', () => {
    const config = import.meta.server ? useRuntimeConfig() : null
    return { siteUrl: httpsUrl(config?.demoSiteUrl), expiredUrl: httpsUrl(config?.demoExpiredUrl) }
  })
}

export function useDemoHost() {
  return useState('liwan:demo-host', () => import.meta.server && DEMO_TENANT_ID.test(useRequestEvent()?.context.tenant?.tenantId ?? ''))
}
