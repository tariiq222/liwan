// Query keys of the subscriptions application. Every key starts with `['subscriptions']`; the settings are per company
// like the subscriptions they govern.
export const subscriptionsKeys = {
  all: ['subscriptions'] as const,
  list: (params: object) => ['subscriptions', 'list', params] as const,
  detail: (id: number) => ['subscriptions', 'record', id] as const,
  logs: (id: number) => ['subscriptions', 'record', id, 'log'] as const,
  log: (id: number, params: object) => ['subscriptions', 'record', id, 'log', params] as const,
  settings: (companyId: number | undefined) => ['subscriptions', 'settings', { companyId }] as const,
}
