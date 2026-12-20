// Query keys of the inventory application. Every key starts with `['inventory']`; the settings are per company like the
// stock they govern.
export const inventoryKeys = {
  all: ['inventory'] as const,
  stock: (params: object) => ['inventory', 'stock', params] as const,
  moves: (params: object) => ['inventory', 'moves', params] as const,
  pickings: (params: object) => ['inventory', 'pickings', 'list', params] as const,
  picking: (id: number) => ['inventory', 'pickings', 'record', id] as const,
  adjustments: (params: object) => ['inventory', 'adjustments', params] as const,
  scraps: (params: object) => ['inventory', 'scraps', params] as const,
  warehouses: ['inventory', 'warehouses'] as const,
  locations: (params: object) => ['inventory', 'locations', 'list', params] as const,
  location: (id: number) => ['inventory', 'locations', 'record', id] as const,
  settings: (companyId: number | undefined) => ['inventory', 'settings', { companyId }] as const,
  presets: (companyId: number | undefined) => ['inventory', 'presets', { companyId }] as const,
  valuation: (companyId: number | undefined) => ['inventory', 'valuation', 'state', { companyId }] as const,
  closingPreview: (companyId: number | undefined, date: string) => ['inventory', 'valuation', 'preview', { companyId, date }] as const,
  valuationAll: ['inventory', 'valuation'] as const,
}
