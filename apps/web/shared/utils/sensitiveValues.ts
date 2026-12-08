/**
 * The values with a fixed shape that a text must not carry out of the product: Saudi national ID and iqama numbers, IBANs,
 * payment card numbers, phone numbers (Saudi mobile and landline, and any international number) and emails. The AI outbound policy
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

// The characters read as a space, spelled out because `\s` differs between JavaScript and Python: the whitespace of both and
// the invisible direction and joining marks that sit inside numbers in right-to-left text.
const SPACE = String.raw`\t\n\v\f\r \x1c-\x1f\x85\xa0\u061c\u1680\u2000-\u200f\u2028-\u202f\u205f-\u2069\u3000\ufeff`
// A separator inside a written number: a space, a dot or a hyphen; between the groups of an IBAN or a card a slash too.
const SEP = String.raw`[${SPACE}.\-]?`
const BREAK = String.raw`[${SPACE}.\-/]`
const GROUP_BREAK = new RegExp(BREAK, 'g')
const E164_DIGITS = String.raw`[1-9](?:[${SPACE}.\-()]{0,2}[0-9]){7,14}(?![0-9])`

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

// The IBAN length of each country of the ISO 13616 registry.
const IBAN_LENGTHS = new Map([
  'AD24 AE23 AL28 AT20 AZ28 BA20 BE16 BG22 BH22 BI27 BR29 BY28 CH21 CR22 CY28 CZ24 DE22 DJ27 DK18 DO28 EE20 EG29 ES24',
  'FI18 FK18 FO18 FR27 GB22 GE22 GI23 GL18 GR27 GT28 HN28 HR21 HU28 IE22 IL23 IQ23 IS26 IT27 JO30 KW30 KZ20 LB28 LC32',
  'LI21 LT20 LU20 LV21 LY25 MC27 MD24 ME22 MK19 MN20 MR27 MT31 MU30 NI28 NL18 NO15 OM23 PK24 PL28 PS29 PT25 QA29 RO24',
  'RS22 RU33 SA24 SC31 SD18 SE24 SI19 SK24 SM27 SO23 ST25 SV28 TL23 TN24 TR26 UA29 VA22 VG24 XK20 YE30',
].join(' ').split(' ').map(entry => [entry.slice(0, 2), Number(entry.slice(2))]))

/** The ISO 13616 check: the first four characters moved to the end and letters read as 10 to 35, the number is 1 modulo 97. */
function passesIbanCheck(value: string): boolean {
  let remainder = 0
  for (const char of value.slice(4) + value.slice(0, 4)) {
    const number = Number.parseInt(char, 36)
    remainder = (remainder * (number > 9 ? 100 : 10) + number) % 97
  }
  return remainder === 1
}

/** How much of `written` is a listed country's IBAN: as many characters as it writes, with check digits that hold. 0: none. */
function listedIbanLength(written: string): number {
  const length = IBAN_LENGTHS.get(written.slice(0, 2).toUpperCase())
  if (!length) return 0
  let value = ''
  let end = 0
  while (end < written.length && value.length < length) {
    const char = written[end++]!
    if (/[0-9A-Za-z]/.test(char)) value += char
  }
  return value.length === length && passesIbanCheck(value) ? end : 0
}

/** How much of `written` holds up: all of it, or what is left once the groups that only followed the value are cut off. 0: none. */
function checkedLength(written: string, holds: (value: string) => boolean): number {
  const ends = [...written.matchAll(GROUP_BREAK)].map(match => match.index).concat(written.length)
  return ends.reverse().find(end => holds(written.slice(0, end).replace(GROUP_BREAK, ''))) ?? 0
}

const isUnlistedIban = (value: string) => value.length >= 15 && value.length <= 34 && passesIbanCheck(value)
/** A country the table does not list: any length ISO 13616 allows, with check digits that hold. 0: none, or a listed country. */
const unlistedIbanLength = (written: string) => (IBAN_LENGTHS.has(written.slice(0, 2)) ? 0 : checkedLength(written, isUnlistedIban))

const cardLength = (written: string) => checkedLength(written, isCardNumber)

const saudiIdLength = (written: string) => (isSaudiId(written.replace(GROUP_BREAK, '')) ? written.length : 0)

/** `kind` null: set aside, not withheld. `accept` answers how much of a candidate is a value. */
type Pattern = { kind: ScannedKind | null; shape: RegExp; accept?: (written: string) => number }

const shape = (source: string) => new RegExp(source, 'g')

// Order matters: an IBAN contains digit runs and an email may contain one, so the longer shapes are taken first; a span
// once taken is masked, so a later pattern never matches inside it. A pattern errs towards withholding: a few extra
// characters withheld are better than a value sent. A shape with a capture is a lookahead, tried at every start, so a
// candidate that fails its check hides no value inside it.
const PATTERNS: Pattern[] = [
  // Every part is bounded (RFC 5321 sizes), so a long run without a match costs linear time, not quadratic.
  { kind: 'email', shape: /[\p{L}\p{N}._%+-]{1,64}@[\p{L}\p{N}-]{1,63}(?:\.[\p{L}\p{N}-]{1,63}){0,8}\.[\p{L}\p{Nl}\p{No}]{2,24}/gu },
  // A Saudi IBAN is withheld on its shape alone: written in digits, glued to other text included; with letters, when no letter
  // leads it, so a word ending in "sa" starts none.
  { kind: 'iban', shape: shape(String.raw`(?<![A-Za-z])[Ss][Aa](?:${BREAK}?[0-9]){2}(?:${BREAK}?[0-9A-Za-z]){20}|[Ss][Aa](?:${BREAK}?[0-9]){22}`) },
  // Another country's needs its length and check digits, in any case.
  { kind: 'iban', shape: shape(String.raw`(?<![0-9A-Za-z])(?=([A-Za-z]{2}[0-9]{2}(?:${BREAK}?[0-9A-Za-z]){11,30}))`), accept: listedIbanLength },
  // A country the table lacks is read in capitals only, ending a word: with no length to hold it to, words would pass for one.
  { kind: 'iban', shape: shape(String.raw`(?<![0-9A-Za-z])(?=([A-Z]{2}[0-9]{2}(?:${BREAK}?[0-9A-Z]){11,30}(?![0-9A-Za-z])))`), accept: unlistedIbanLength },
  // Dates and times are set aside: their digits would otherwise read as an identity or a phone number. A date that goes on
  // into more digits, or after a space into two that are no hour, is the head of a longer number, not a date.
  { kind: null, shape: shape(String.raw`(?<![0-9])(?:(?:19|20)[0-9]{2}[\-/.](?:0[1-9]|1[0-2])[\-/.](?:0[1-9]|[12][0-9]|3[01])|(?:0[1-9]|[12][0-9]|3[01])[\-/.](?:0[1-9]|1[0-2])[\-/.](?:19|20)[0-9]{2})(?![\-/.]?[0-9])(?![${SPACE}](?!(?:[01][0-9]|2[0-3])(?![0-9]))[0-9]${SEP}[0-9](?![\-/.]?[0-9]))|(?<![0-9])(?:[01][0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9])?(?![0-9])`) },
  // A card in groups of four digits or more (the last may be shorter), or without breaks. After a plus, only a number too
  // long to be a phone.
  { kind: 'card', shape: shape(String.raw`(?<![0-9])(?:(?<!\+)|(?=[0-9]{16}))(?=([0-9]{4,19}(?:${BREAK}[0-9]{4,15}){0,3}(?:${BREAK}[0-9]{1,3})?(?![0-9])))`), accept: cardLength },
  // Saudi mobile (05) and landline (011 to 017) numbers, with or without the country code.
  { kind: 'phone', shape: shape(String.raw`(?<![0-9+])(?:\(?(?:\+|00)?966\)?${SEP}(?:\(?0\)?${SEP})?(?:5${SEP}[0-9]|1${SEP}[1-467])|05${SEP}[0-9]|\(05[0-9]\)|\(01[1-467]\)|01[1-467])(?:${SEP}[0-9]){7}(?![0-9])`) },
  // The same written with slashes, in its usual grouping only: a slash elsewhere belongs to a date or a reference.
  { kind: 'phone', shape: shape(String.raw`(?<![0-9+/])0(?:5[0-9]|1[1-467])/[0-9]{3}/[0-9]{4}(?![0-9])`) },
  // Any other international number: 8 to 15 digits after a plus, or after the 00 prefix.
  { kind: 'phone', shape: shape(String.raw`(?<![0-9A-Za-z+])\(?\+${E164_DIGITS}`) },
  { kind: 'phone', shape: shape(String.raw`(?<![0-9A-Za-z+])(?<![0-9][.,])\(?00${SEP}${E164_DIGITS}`) },
  { kind: 'national_id', shape: shape(String.raw`(?<![0-9])[12](?:${SEP}[0-9]){9}(?![0-9])`), accept: saudiIdLength },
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
  for (const { kind, shape, accept } of PATTERNS) {
    if (kind === 'email' && !scanned.includes('@')) continue
    const found: Span[] = []
    let taken = 0
    for (const match of scanned.matchAll(shape)) {
      if (match.index < taken) continue
      const written = match[1] ?? match[0]
      const length = accept ? accept(written) : written.length
      if (!length) continue
      taken = match.index + length
      found.push({ start: match.index, end: taken })
    }
    if (found.length === 0) continue
    // A taken span is masked, so indices stay aligned and no later pattern matches inside it.
    scanned = masked(scanned, found)
    if (kind) spans.push(...found.map(span => ({ ...span, kind })))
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
