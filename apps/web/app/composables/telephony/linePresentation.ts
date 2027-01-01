import type {
  TelephonyLine,
  TelephonyLineKind,
  TelephonyLineList,
  TelephonyLineState,
  TelephonyLineWrite,
} from '@liwan/contracts'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'

export const TELEPHONY_LINES_KEY = ['telephony', 'lines'] as const
export const TELEPHONY_EXTENSIONS_KEY = ['telephony', 'extensions'] as const
export const TELEPHONY_HOST_INFO_KEY = ['telephony', 'lines', 'host-info'] as const

export const LINE_STATE_TONE: Record<TelephonyLineState, StatusTone> = {
  connected: 'success',
  untested: 'neutral',
  unregistered: 'warning',
  failed: 'destructive',
}

export const LINE_KIND_LABEL_KEY: Record<TelephonyLineKind, string> = {
  sip_trunk: 'telephony.settings.lineKindSipTrunk',
  analog_gateway: 'telephony.settings.lineKindAnalogGateway',
  mobile_gateway: 'telephony.settings.lineKindMobileGateway',
  pbx_link: 'telephony.settings.lineKindPbxLink',
}

/** Drops one-time provisioning credentials before storing a line in the shared query cache. */
export function stripLineProvisioning(written: TelephonyLineWrite): TelephonyLine {
  const { provisioning: _provisioning, ...line } = written
  return line
}

/** Inserts or updates one line in the list cache, clearing `isDefaultOutbound` on siblings if this line became default. */
export function upsertLineInList(current: TelephonyLineList | undefined, line: TelephonyLine): TelephonyLineList {
  const base = current ?? { items: [], total: 0 }
  const exists = base.items.some(item => item.id === line.id)
  const items = exists
    ? base.items.map(item => (item.id === line.id ? line : line.isDefaultOutbound ? { ...item, isDefaultOutbound: false } : item))
    : [...base.items.map(item => (line.isDefaultOutbound ? { ...item, isDefaultOutbound: false } : item)), line]
  return { items, total: exists ? base.total : base.total + 1 }
}

/** Removes one line from the list cache after deletion. */
export function removeLineFromList(current: TelephonyLineList | undefined, lineId: number): TelephonyLineList {
  if (!current) return { items: [], total: 0 }
  const items = current.items.filter(item => item.id !== lineId)
  return { items, total: Math.max(0, items.length) }
}
