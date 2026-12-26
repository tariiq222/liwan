import { MeSchema, type PurchaseSettings, type PurchaseSettingsPreset } from '@liwan/contracts'
import { me } from '../fixtures/pmo'

// The wire shapes the purchase settings stories share: the tenant singleton, an approval process that can decide, and the presets.
export const purchaseSettings: PurchaseSettings = {
  order_approval: 'off',
  order_threshold: 0,
  currency: { id: 2, name: 'SAR', symbol: 'ر.س' },
  receipt_mode: 'manual',
  receipt_mode_effective: 'manual',
  approval: { process: null, ready: false, blocked_companies: [{ id: me.company.id, name: me.company.name, reason: 'no_process' }] },
  revision: 3,
  can_manage: true,
}
export const purchaseSettingsReady: PurchaseSettings = {
  ...purchaseSettings,
  order_approval: 'above_threshold',
  order_threshold: 25000,
  approval: { process: { id: 7, name: 'اعتماد أوامر الشراء' }, ready: true, blocked_companies: [] },
}

export const purchasePresets: PurchaseSettingsPreset[] = [
  { key: 'services', values: { receipt_mode: 'manual' }, matches: true },
  { key: 'trading', values: { receipt_mode: 'manual' }, matches: true },
  { key: 'contracting', values: { receipt_mode: 'manual' }, matches: true },
  { key: 'import_distribution', values: { receipt_mode: 'manual' }, matches: true },
]

export const PURCHASE_SETTINGS_CAPABILITIES = ['purchase.orders.read', 'purchase.settings.manage']
export const meWith = (capabilities: string[]) => MeSchema.parse({ ...me, capabilities, home_capabilities: capabilities })
