import type { FinanceBankImport, FinanceBankImportFormat, FinanceBankImportMapping, FinanceBankImportPreview, FinanceBankImportRead } from '@liwan/contracts'
import { roundMoney, sameMoney } from './bankModel'

/** The server refuses larger files (2 MiB); the screen says so before reading one. */
export const IMPORT_MAX_BYTES = 2 * 1024 * 1024
export const IMPORT_DELIMITERS = [',', ';', '\t', '|'] as const
export const IMPORT_DATE_FORMATS = ['YYYY-MM-DD', 'DD/MM/YYYY', 'DD-MM-YYYY', 'MM/DD/YYYY', 'YYYY/MM/DD', 'DD.MM.YYYY'] as const
export const IMPORT_MAPPING_FIELDS = ['date', 'payment_ref', 'amount', 'debit', 'credit'] as const
export type ImportMappingField = typeof IMPORT_MAPPING_FIELDS[number]

/** Reka UI rejects an empty string as a SelectItem value; the draft still uses '' for "automatic" / "not mapped". */
export const IMPORT_SELECT_NONE = '__none'

export interface ImportSelectOption {
  value: string
  label: string
}

export const toSelectValue = (value: string): string => (value === '' ? IMPORT_SELECT_NONE : value)
export const fromSelectValue = (value: unknown): string => (typeof value === 'string' && value !== IMPORT_SELECT_NONE ? value : '')

/** Column options for a CSV mapping select: blank headers are omitted (they cannot be named), while headerless files keep every original position. */
export function importColumnOptions(columns: readonly string[], hasHeader: boolean, notMappedLabel: string): ImportSelectOption[] {
  const options: ImportSelectOption[] = [{ value: IMPORT_SELECT_NONE, label: notMappedLabel }]
  columns.forEach((name, index) => {
    if (hasHeader && name.trim() === '') return
    options.push({ value: hasHeader ? name : String(index), label: name.trim() ? name : String(index) })
  })
  return options
}

const SNIFFED_BYTES = 1024
const BYTE_ORDER_MARKS = [
  { bytes: [0xEF, 0xBB, 0xBF], label: 'utf-8' },
  { bytes: [0xFF, 0xFE], label: 'utf-16le' },
  { bytes: [0xFE, 0xFF], label: 'utf-16be' },
]

/** The charset a statement file declares: a byte order mark, an XML declaration, or the OFX 1 header (`CHARSET:1252`); UTF-8 when it declares none (`ENCODING:UTF-8` and `USASCII` are UTF-8 too). */
export function declaredCharset(bytes: Uint8Array): string {
  const mark = BYTE_ORDER_MARKS.find(({ bytes: prefix }) => prefix.every((byte, index) => bytes[index] === byte))
  if (mark) return mark.label
  const head = new TextDecoder('latin1').decode(bytes.subarray(0, SNIFFED_BYTES))
  const xml = /^\s*<\?xml[^>]*encoding\s*=\s*["']([^"']+)["']/i.exec(head)
  if (xml) return xml[1]!.trim()
  const code = /^CHARSET:\s*(\d+)/im.exec(head)
  if (code) return `windows-${code[1]}`
  return 'utf-8'
}

/** The text of an uploaded statement file in its declared charset; `lossy` when a byte had no character (or the charset is unknown), so the text cannot be trusted. */
export function decodeStatementFile(buffer: ArrayBuffer): { text: string, lossy: boolean } {
  const bytes = new Uint8Array(buffer)
  try {
    const text = new TextDecoder(declaredCharset(bytes)).decode(bytes)
    return { text, lossy: text.includes('\uFFFD') }
  } catch {
    return { text: '', lossy: true }
  }
}

export interface BankImportDraft {
  journalId: number | null
  fileName: string
  content: string
  /** What the server found the file to be when it read it; empty until then. */
  format: FinanceBankImportFormat | ''
  /** Empty lets the server detect it. */
  delimiter: string
  hasHeader: boolean
  dateFormat: typeof IMPORT_DATE_FORMATS[number]
  decimalSeparator: '.' | ','
  /** A column header, or its position when the file has no header; empty = not mapped. */
  mapping: Record<ImportMappingField, string>
  name: string
  balanceStart: string
  balanceEnd: string
  skipDuplicates: boolean
}

export function emptyImportDraft(): BankImportDraft {
  return {
    journalId: null, fileName: '', content: '', format: '', delimiter: '', hasHeader: true, dateFormat: 'YYYY-MM-DD', decimalSeparator: '.',
    mapping: { date: '', payment_ref: '', amount: '', debit: '', credit: '' }, name: '', balanceStart: '', balanceEnd: '', skipDuplicates: true,
  }
}

/** OFX and CAMT files carry their own layout: no delimiter, header, date format or mapping applies to them. */
export const isStatementFile = (format: BankImportDraft['format']): format is 'ofx' | 'camt' => format === 'ofx' || format === 'camt'

/** The answer to a read without a mapping is the lines of an OFX or CAMT file, or the columns of a CSV one. */
export const readFoundLines = (read: FinanceBankImportRead): read is FinanceBankImportPreview => 'lines' in read

const fileBody = (draft: BankImportDraft) => ({ journal_id: draft.journalId!, content: draft.content })

function csvFileBody(draft: BankImportDraft) {
  return {
    ...fileBody(draft),
    ...(draft.format === 'csv' ? { format: 'csv' as const } : {}),
    ...(draft.delimiter ? { delimiter: draft.delimiter as typeof IMPORT_DELIMITERS[number] } : {}),
    has_header: draft.hasHeader,
    date_format: draft.dateFormat,
    decimal_separator: draft.decimalSeparator,
  }
}

/** The first read of a file: only the journal and the text, so the server finds the format and no CSV-only option can be refused for an OFX or CAMT file. */
export const detectionBody = fileBody

/** Whether the user chose CSV options that the detecting read did not carry, so a CSV file has to be read again with them. */
export const csvOptionsChosen = (draft: Pick<BankImportDraft, 'delimiter' | 'hasHeader'>) => draft.delimiter !== '' || !draft.hasHeader

/** What describes how to read the file once its format is known, shared by the preview and the import. */
export function importFileBody(draft: BankImportDraft) {
  return isStatementFile(draft.format) ? { ...fileBody(draft), format: draft.format } : csvFileBody(draft)
}

const columnRef = (value: string, hasHeader: boolean) => hasHeader ? value : Number(value)

/** The mapping the server needs: date, reference, and either one amount column or a debit and a credit pair; otherwise null. */
export function importMapping(draft: Pick<BankImportDraft, 'mapping' | 'hasHeader'>): FinanceBankImportMapping | null {
  const { mapping, hasHeader } = draft
  const value = (field: ImportMappingField) => mapping[field] === '' ? undefined : columnRef(mapping[field], hasHeader)
  const amount = value('amount')
  const debit = value('debit')
  const credit = value('credit')
  if (value('date') === undefined || value('payment_ref') === undefined) return null
  if (amount === undefined && (debit === undefined || credit === undefined)) return null
  return {
    date: value('date')!,
    payment_ref: value('payment_ref')!,
    ...(amount !== undefined ? { amount } : { debit: debit!, credit: credit! }),
  }
}

/** Fills only the fields the user has not mapped yet from the server's suggestion. */
export function applySuggestedMapping(draft: BankImportDraft, suggested: Record<string, string>) {
  for (const field of IMPORT_MAPPING_FIELDS) if (!draft.mapping[field] && suggested[field]) draft.mapping[field] = suggested[field]
}

/** The balances an OFX or CAMT file suggests, as the text the balance fields hold; empty where the file does not say. */
export function suggestedBalances(preview: Pick<FinanceBankImportPreview, 'balance_start' | 'balance_end_real'>) {
  return {
    balanceStart: preview.balance_start === null ? '' : String(preview.balance_start),
    balanceEnd: preview.balance_end_real === null ? '' : String(preview.balance_end_real),
  }
}

export function importBody(draft: BankImportDraft): FinanceBankImport | null {
  const start = draft.balanceStart.trim() === '' ? Number.NaN : Number(draft.balanceStart)
  const end = draft.balanceEnd.trim() === '' ? Number.NaN : Number(draft.balanceEnd)
  if (!draft.journalId || !draft.content || !Number.isFinite(start) || !Number.isFinite(end)) return null
  const options = { balance_start: start, balance_end_real: end, skip_duplicates: draft.skipDuplicates, ...(draft.name.trim() ? { name: draft.name.trim() } : {}) }
  if (isStatementFile(draft.format)) return { ...fileBody(draft), format: draft.format, ...options }
  const mapping = importMapping(draft)
  return mapping ? { ...csvFileBody(draft), mapping, ...options } : null
}

/** The closing balance the file's new lines lead to; the bank's printed one must equal it. */
export function expectedClosing(balanceStart: string, preview: Pick<FinanceBankImportPreview, 'summary'>): number | null {
  const start = balanceStart.trim() === '' ? Number.NaN : Number(balanceStart)
  return Number.isFinite(start) ? roundMoney(start + preview.summary.total) : null
}

export function closingMatches(draft: Pick<BankImportDraft, 'balanceStart' | 'balanceEnd'>, preview: Pick<FinanceBankImportPreview, 'summary'>): boolean {
  const expected = expectedClosing(draft.balanceStart, preview)
  const end = draft.balanceEnd.trim() === '' ? Number.NaN : Number(draft.balanceEnd)
  return expected !== null && Number.isFinite(end) && sameMoney(expected, end)
}
