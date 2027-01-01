import { http, HttpResponse } from 'msw'
import { companySite, connections, providers, siteComponents, siteOptions, sites, turnstile, turnstileProvider } from './integrationFixtures'

/** The reads every website story needs, each one replaceable by a handler listed before these. */
export const siteHandlers = [
  http.get('/api/v1/integrations/sites', () => HttpResponse.json(sites)),
  http.get('/api/v1/integrations/sites/:id', () => HttpResponse.json(companySite)),
  http.get('/api/v1/integrations/site-components', () => HttpResponse.json(siteComponents)),
  http.get('/api/v1/integrations/site-components/:key/options/:path', () => HttpResponse.json(siteOptions)),
  http.get('/api/v1/integrations/connections', () => HttpResponse.json({ items: [...connections.items, turnstile], total: connections.total + 1 })),
  http.get('/api/v1/integrations/providers', () => HttpResponse.json({ items: [...providers.items, turnstileProvider], total: providers.total + 1 })),
]
