/** The machine namespace of the integration keys (owner decision F, 2026-12-21): other servers, and browsers on other origins
 * holding a publishable key, call it with `Authorization: Bearer <key>` and no cookie. Not `/api/v1/integrations/` (plural),
 * which is the session settings API. */
export const INTEGRATION_API_NAMESPACE = '/api/v1/integration/'
