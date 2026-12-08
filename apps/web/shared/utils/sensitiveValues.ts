/**
 * The values with a fixed shape that a text must not carry out of the product: Saudi national ID and iqama numbers, IBANs,
 * payment card numbers, phone numbers (Saudi mobile and landline, and any E.164 number) and emails. The AI outbound policy
 * (`server/utils/ai/outbound.ts`) and the error reports (`errorReportScrub.ts`) share this scan, and the browser imports it
 * too, so it is pure: no Node or Nitro API.
 *
 * `odoo-addons/liwan_platform/outbound_scan.py` ports the same patterns for the knowledge text Odoo indexes. Keep the patterns of
 * the two in step: `odoo-addons/liwan_platform/tests/outbound_cases.json` holds the cases both are tested against.
 */
export type ScannedKind = 'national_id' | 'iban' | 'card' | 'phone' | 'email'

/** What stands where a value was withheld for good. */
export const WITHHELD: Record<ScannedKind, string> = {
  national_id: '[national_id withheld]',
  iban: '[iban withheld]',
  card: '[card withheld]',
  phone: '[phone withheld]',
  email: '[email withheld]',
}

// Arabic-Indic and Extended Arabic-Indic digits are matched as their Latin digits: one character each, so indices stay put.
const ARABIC_DIGITS = /[٠-٩۰-۹]/g
const latinDigits = (text: string) => text.replace(ARABIC_DIGITS, digit => String((digit.charCodeAt(0) & 0xF)))

// A separator inside a written number: a space (no-break included), a dot or a hyphen.
const SEP = '[\\s.\\-]?'

/** The Luhn rule: every second digit from the right is doubled and the digit sum is a multiple of ten. */
function passesLuhn(digits: string): boolean {
  let sum = 0
  for (let index = 0; index < digits.length; index += 1) {
    const digit = Number(digits[digits.length - 1 - index])
    const doubled = index % 2 === 1 ? digit * 2 : digit
    sum += doubled > 9 ? doubled - 9 : doubled
  }
  return sum % 10 === 0
}

/** The check digit of a Saudi national ID or iqama number (the Luhn rule on ten digits): it keeps ordinary numbers through. */
export function isSaudiId(digits: string): boolean {
  return digits.length === 10 && passesLuhn(digits)
}

// The leading digits the card networks issue (Visa, Mastercard, Amex, Diners, JCB, Discover, UnionPay, Maestro, mada). With
// the Luhn rule it keeps timestamps, dated references and phone numbers through.
const CARD_PREFIX = /^(?:4|5|6|3[04-8]|2[2-7]|9682)/
const isCardNumber = (digits: string) => digits.length >= 13 && digits.length <= 19 && CARD_PREFIX.test(digits) && passesLuhn(digits)

/** The ISO 13616 check: the first four characters moved to the end and letters read as 10 to 35, the number is 1 modulo 97. */
function isIban(value: string): boolean {
  if (value.length < 15 || value.length > 34) return false
  let remainder = 0
  for (const char of value.slice(4) + value.slice(0, 4)) {
    const number = Number.parseInt(char, 36)
    remainder = (remainder * (number > 9 ? 100 : 10) + number) % 97
  }
  return remainder === 1
}

const GROUP_BREAK = /[\s.\-]/g

/** How much of `written` holds up: all of it, or what is left once the groups that only followed the value are cut off. 0: none. */
function checkedLength(written: string, holds: (value: string) => boolean): number {
  const ends = [...written.matchAll(GROUP_BREAK)].map(match => match.index).concat(written.length)
  return ends.reverse().find(end => holds(written.slice(0, end).replace(GROUP_BREAK, ''))) ?? 0
}

type Pattern = { kind: ScannedKind; shape: RegExp; holds?: (value: string) => boolean }

// Order matters: an IBAN contains digit runs and an email may contain one, so the longer shapes are taken first; a span
// once taken is masked, so a later pattern never matches inside it. A pattern errs towards withholding: a few extra
// characters withheld are better than a value sent. A shape with `holds` is taken only when its check passes.
const PATTERNS: Pattern[] = [
  // Every part is bounded (RFC 5321 sizes), so a long run without a match costs linear time, not quadratic.
  { kind: 'email', shape: /[\p{L}\p{N}._%+-]{1,64}@[\p{L}\p{N}-]{1,63}(?:\.[\p{L}\p{N}-]{1,63}){0,8}\.\p{L}{2,24}/gu },
  // A Saudi IBAN is withheld on its shape alone; any other country's needs its check digits.
  { kind: 'iban', shape: new RegExp(`SA${SEP}\\d${SEP}\\d(?:${SEP}[0-9A-Z]){20}`, 'gi') },
  { kind: 'iban', shape: /(?<![0-9A-Za-z])[A-Z]{2}\d{2}(?:[\s\-]?[0-9A-Z]){11,30}(?![0-9A-Za-z])/g, holds: isIban },
  // A card as it is printed (fours, or 4-6-5 and 4-6-4) or typed without breaks.
  { kind: 'card', shape: /(?<![0-9A-Za-z+])(?:\d{4}([\s\-])\d{4}\1\d{4}\1\d{1,4}(?:\1\d{3})?|\d{4}([\s\-])\d{6}\2\d{4,5}|\d{13,19})(?![0-9A-Za-z])/g, holds: isCardNumber },
  // Saudi mobile (05) and landline (011 to 017) numbers, with or without the country code.
  { kind: 'phone', shape: new RegExp(`(?<![\\d+])(?:\\(?(?:\\+|00)?966\\)?${SEP}(?:\\(?0\\)?${SEP})?(?:5${SEP}\\d|1${SEP}[1-467])|05${SEP}\\d|\\(01[1-467]\\)|01[1-467])(?:${SEP}\\d){7}(?!\\d)`, 'g') },
  // Any other number written in the international (E.164) form: a plus, then 8 to 15 digits.
  { kind: 'phone', shape: /(?<![0-9A-Za-z+])\(?\+[1-9](?:[\s.\-()]{0,2}\d){7,14}(?!\d)/g },
  { kind: 'national_id', shape: new RegExp(`(?<!\\d)[12](?:${SEP}\\d){9}(?!\\d)`, 'g'), holds: isSaudiId },
]

export type Span = { start: number; end: number }
export type ScannedSpan = Span & { kind: ScannedKind }

/** `text` with each span replaced by a filler of the same length (no digit, letter or @), built in one pass. */
function masked(text: string, spans: Span[]): string {
  const parts: string[] = []
  let cursor = 0
  for (const span of spans) {
    parts.push(text.slice(cursor, span.start), '\u0000'.repeat(span.end - span.start))
    cursor = span.end
  }
  parts.push(text.slice(cursor))
  return parts.join('')
}

/** Every covered value of `text`, ascending and non-overlapping. Text inside a `skip` span (ascending) is left unscanned. */
export function findSensitiveSpans(text: string, skip: Span[] = []): ScannedSpan[] {
  let scanned = masked(latinDigits(text), skip)
  const spans: ScannedSpan[] = []
  for (const { kind, shape, holds } of PATTERNS) {
    if (kind === 'email' && !scanned.includes('@')) continue
    const found: ScannedSpan[] = []
    for (const match of scanned.matchAll(shape)) {
      const length = holds ? checkedLength(match[0], holds) : match[0].length
      if (length) found.push({ start: match.index, end: match.index + length, kind })
    }
    if (found.length === 0) continue
    // A taken span is masked, so indices stay aligned and no later pattern matches inside it.
    scanned = masked(scanned, found)
    spans.push(...found)
  }
  return spans.sort((left, right) => left.start - right.start)
}

/** `text` with every covered value replaced by the marker of its kind. */
export function withholdSensitive(text: string): string {
  const spans = findSensitiveSpans(text)
  if (spans.length === 0) return text
  const parts: string[] = []
  let cursor = 0
  for (const { start, end, kind } of spans) {
    parts.push(text.slice(cursor, start), WITHHELD[kind])
    cursor = end
  }
  parts.push(text.slice(cursor))
  return parts.join('')
}

/** `transform` applied to every string of a JSON value (object keys excepted: they are field names, never data). */
export function mapStrings<T>(value: T, transform: (text: string) => string): T {
  if (typeof value === 'string') return transform(value) as T
  if (Array.isArray(value)) return value.map(item => mapStrings(item, transform)) as T
  if (value !== null && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, mapStrings(item, transform)])) as T
  }
  return value
}
