import type { TelephonyQueueMetrics, TelephonyQueueReport } from '@liwan/contracts'

/** Filters are kept in the address; malformed dates reach the API's explicit validation. */
export function reportFilters(query: Record<string, unknown>, today: string) {
  const text = (value: unknown) => Array.isArray(value) ? String(value[0] ?? '') : typeof value === 'string' ? value : undefined
  const id = (value: unknown) => {
    const parsed = Number(text(value))
    return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : undefined
  }
  const timeZone = text(query.timeZone)
  return { ...(query.companyId !== undefined ? { companyId: query.companyId } : {}), ...(timeZone !== undefined ? { timeZone } : {}), from: text(query.from) ?? `${today.slice(0, 7)}-01`, to: text(query.to) ?? today, queueId: id(query.queueId), user_id: id(query.user_id) }
}

/** A protected link names exactly one company; never reinterpret or switch that context implicitly. */
export function reportCompanyContext(value: unknown, activeCompanyId: number | undefined): 'none' | 'match' | 'mismatch' | 'invalid' {
  if (value === undefined) return 'none'
  if (typeof value !== 'string' || !/^[1-9]\d*$/.test(value) || !Number.isSafeInteger(Number(value))) return 'invalid'
  return Number(value) === activeCompanyId ? 'match' : 'mismatch'
}

const METRICS = ['total', 'answered', 'abandoned', 'other', 'waitSeconds', 'waitCount', 'averageWaitSeconds', 'talkSeconds', 'talkCount', 'averageTalkSeconds', 'recordingsAvailable'] as const satisfies readonly (keyof TelephonyQueueMetrics)[]

/** A UTF-8 CSV of the same authorized aggregates the page displays; formula-like text stays literal. */
export function reportCsv(report: TelephonyQueueReport, t: (key: string) => string): string {
  const cell = (value: string | number | null) => {
    let text = value === null ? '' : String(value)
    if (/^[\s\uFEFF]*[=+@-]/u.test(text) || /^[\t\r\n]/u.test(text)) text = `'${text}`
    return `"${text.replaceAll('"', '""')}"`
  }
  const values = (metrics: TelephonyQueueMetrics) => METRICS.map(key => metrics[key])
  const rows: (string | number | null)[][] = [
    [t('telephony.reports.from'), report.from, t('telephony.reports.to'), report.to, report.timeZone],
    [t('telephony.reports.breakdown'), t('telephony.reports.name'), ...METRICS.map(key => t(`telephony.reports.${key}`))],
    [t('telephony.reports.summary'), '', ...values(report.summary)],
    ...report.byQueue.map(row => [t('telephony.reports.byQueue'), row.queue.name, ...values(row)]),
    ...report.byAgent.map(row => [t('telephony.reports.byAgent'), row.agent?.name ?? t('telephony.reports.unassigned'), ...values(row)]),
    ...report.byDate.map(row => [t('telephony.reports.byDate'), row.date, ...values(row)]),
  ]
  return `\uFEFF${rows.map(row => row.map(cell).join(',')).join('\r\n')}`
}
