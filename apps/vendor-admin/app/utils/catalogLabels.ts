import { humanizeId } from '@liwan/ui/app/utils/humanizeId'

const labelKeys: Record<string, Record<string, string>> = {
  module: { liwan_core: 'core', liwan_platform: 'platform', liwan_api: 'api', liwan_pmo: 'projects', liwan_meetings: 'meetings', liwan_hr: 'people', liwan_chat: 'messaging' },
  feature: { 'boolean:pmo.enabled': 'projects', 'boolean:meetings.enabled': 'meetings', 'boolean:hr.enabled': 'hr', 'boolean:chat.enabled': 'chat', 'limit:users.limit': 'users', 'limit:storage.limit_mb': 'storage', 'limit:projects.max_projects': 'projectLimit' },
}

/** A catalog value's readable name: an application module or a feature maps to its locale key, and anything else passes through. */
export function catalogLabel(kind: 'module' | 'feature', value: string, t: (key: string) => string): string {
  const key = labelKeys[kind]?.[value]
  if (key) return t(`vendor.catalog.labels.${kind === 'module' ? 'apps' : 'features'}.${key}`)
  // A newer application's module id reads as its name; other unknown values stay as sent.
  return kind === 'module' && /^(?:liwan|customer)_[a-z0-9_]+$/.test(value) ? humanizeId(value) : value
}

/** An application tier's readable name: its locale key when it has one, else the name the catalog sent, else its id. */
export function tierLabel(id: string, name: string | undefined, t: (key: string) => string, te: (key: string) => boolean): string {
  return te(`vendor.catalog.tiers.${id}`) ? t(`vendor.catalog.tiers.${id}`) : name || id
}

/** The badge of a tier that is not for sale: the always-included core reads as base, any other tier as not for sale yet. */
export function notSellableLabel(id: string, t: (key: string) => string): string {
  return t(id === 'core' ? 'vendor.catalog.app.base' : 'vendor.catalog.app.notForSale')
}
