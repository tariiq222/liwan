/**
 * The outbound data policy's content scan (spec 2026-11-04 §6.12, layer 2). Before a user message, a tool result or a
 * submitted draft leaves this server for the AI service, every sentence that carries a sensitive term is withheld whole
 * (`sensitiveTerms.ts`, nothing restores it), and then every value with a fixed shape that the policy covers is replaced:
 * identity and iqama numbers, IBANs and card numbers by a marker naming their kind (they never come back), phone numbers and
 * emails by a token that carries the value encrypted under a key only this server holds. On the way back (the streamed
 * answer, a tool call's input, a run's history) every token this server issued is replaced by its value again, so the user and
 * the tools see the real number while the provider and the AI service never do. Layer 1 (the tool registry in Odoo) already
 * refuses tools that expose blocked fields; this scan catches the same values inside free text, whatever the provider or key.
 *
 * The value patterns live in `shared/utils/sensitiveValues.ts`, which `odoo-addons/liwan_platform/outbound_scan.py` ports for the
 * knowledge text Odoo indexes; it has no token key, so there every kind is withheld with its marker.
 */
import { createCipheriv, createHash, createHmac, randomBytes, timingSafeEqual } from 'node:crypto'
import { createError, type H3Event } from 'h3'
import type { Owner } from './upstream'
import { findSensitiveSpans, mapStrings, replaceSpans, WITHHELD, type ScannedKind, type Span } from '../../../shared/utils/sensitiveValues'
import { withholdSentences } from './sensitiveTerms'

type TokenKind = Extract<ScannedKind, 'phone' | 'email'>

/**
 * Every token of `text` this server issued, ascending: both scans leave it as it is. Anything that only looks like one (a
 * forged `[phone:…]` around an ID number) is scanned like any other text.
 */
function issuedTokens(text: string, key: TokenKey): Span[] {
  return [...text.matchAll(TOKEN)]
    .filter(([, kind, payload]) => valueOf(key, kind as TokenKind, payload!) !== null)
    .map(match => ({ start: match.index, end: match.index + match[0].length }))
}

// --- Tokens -------------------------------------------------------------------------------------------------------------

// Long enough for the longest email the scan takes (64 + 1 + 255 characters, up to 4 bytes each, plus the IV).
const TOKEN = /\[(phone|email):([A-Za-z0-9_-]{16,1800})\]/g
const SIV_BYTES = 12

/** The two keys a token needs, derived from the server's secret: one encrypts, one authenticates and fixes the IV. */
export type TokenKey = { encryption: Buffer; authentication: Buffer }

/**
 * The keys of one owner: a token restores only for the tenant and user it was issued to, so a token copied into another
 * person's conversation (or a shared company note) stays a token, and one value gets different tokens for different owners.
 */
export function tokenKeyFrom(secret: string, owner: Owner): TokenKey {
  const root = createHmac('sha256', createHash('sha256').update(secret).digest()).update(`${owner.tenant}\u0000${owner.user}`).digest()
  return {
    encryption: createHmac('sha256', root).update('liwan-ai-token-encryption').digest(),
    authentication: createHmac('sha256', root).update('liwan-ai-token-authentication').digest(),
  }
}

let processSecret: string | null = null

/**
 * The token keys of one owner, from the deployment's `NUXT_AI_TOKEN_KEY`. Without one a production server refuses the request
 * (503 `ai_unavailable`): a secret of its own would turn every stored token unreadable at the next restart or on another
 * replica, and a tool would write the token itself into a record. In development a random secret lives as long as this
 * process, and a warning says so once.
 */
export function aiTokenKey(event: H3Event, owner: Owner): TokenKey {
  const configured = useRuntimeConfig(event).aiTokenKey
  if (configured) return tokenKeyFrom(configured, owner)
  if (!import.meta.dev) {
    console.error('[liwan-ai] NUXT_AI_TOKEN_KEY is not set: AI requests are refused')
    throw createError({ statusCode: 503, data: { code: 'ai_unavailable', message: 'the AI token key is not configured' } })
  }
  if (!processSecret) {
    console.warn('NUXT_AI_TOKEN_KEY is not set: AI tokens restore only until this server restarts')
    processSecret = randomBytes(32).toString('hex')
  }
  return tokenKeyFrom(processSecret, owner)
}

/** The synthetic IV of a value: a keyed hash of its kind and value, so one value always gets the same token. */
function syntheticIv(key: TokenKey, kind: TokenKind, value: string): Buffer {
  return createHmac('sha256', key.authentication).update(`${kind}\u0000${value}`).digest().subarray(0, SIV_BYTES)
}

function counterIv(siv: Buffer): Buffer {
  return Buffer.concat([siv, Buffer.alloc(16 - SIV_BYTES)])
}

/** `[kind:payload]`: the value encrypted with AES-256-CTR under its synthetic IV, which also authenticates it. */
function tokenFor(key: TokenKey, kind: TokenKind, value: string): string {
  const siv = syntheticIv(key, kind, value)
  const cipher = createCipheriv('aes-256-ctr', key.encryption, counterIv(siv))
  const sealed = Buffer.concat([siv, cipher.update(value, 'utf8'), cipher.final()])
  return `[${kind}:${sealed.toString('base64url')}]`
}

/** The value of a token this server issued, or null for anything else (a token the model altered, or another key's). */
function valueOf(key: TokenKey, kind: TokenKind, payload: string): string | null {
  const sealed = Buffer.from(payload, 'base64url')
  if (sealed.length <= SIV_BYTES) return null
  const siv = sealed.subarray(0, SIV_BYTES)
  const decipher = createCipheriv('aes-256-ctr', key.encryption, counterIv(siv))
  const value = Buffer.concat([decipher.update(sealed.subarray(SIV_BYTES)), decipher.final()]).toString('utf8')
  return timingSafeEqual(siv, syntheticIv(key, kind, value)) ? value : null
}

// --- Outbound and back --------------------------------------------------------------------------------------------------

const withholdTerms = (text: string, key: TokenKey): string => withholdSentences(text, issuedTokens(text, key))

/**
 * One text as it may leave: sentences with a sensitive term, identity numbers, IBANs and card numbers withheld for good,
 * phone numbers and emails as tokens.
 */
export function protectText(text: string, key: TokenKey): string {
  const allowed = withholdTerms(text, key)
  const spans = findSensitiveSpans(allowed, issuedTokens(allowed, key))
  if (spans.length === 0) return allowed
  const replaced = replaceSpans(allowed, spans, ({ start, end, kind }) => (
    kind === 'phone' || kind === 'email' ? tokenFor(key, kind, allowed.slice(start, end)) : WITHHELD[kind]
  ))
  // A term glued to an email by an invisible mark reads as one word with it, and shows only once the token stands there.
  return withholdTerms(replaced, key)
}

/** Whether `text` holds a token, whole or cut: it reads as its value for the one user it was issued to, and for nobody else. */
export const carriesToken = (text: string): boolean => /\[(?:phone|email):/.test(text)

/** One text with every token this server issued replaced by its value. */
export function restoreText(text: string, key: TokenKey): string {
  if (!text.includes('[')) return text
  return text.replace(TOKEN, (token, kind: TokenKind, payload: string) => valueOf(key, kind, payload) ?? token)
}

export const protectValue = <T>(value: T, key: TokenKey): T => mapStrings(value, text => protectText(text, key))

/** A protected text cut to `max` characters without cutting through a token or a marker (both open with `[`). */
export function boundProtected(text: string, max: number): string {
  if (text.length <= max) return text
  const cut = text.slice(0, max)
  const open = cut.lastIndexOf('[')
  return open > cut.lastIndexOf(']') ? cut.slice(0, open) : cut
}
export const restoreValue = <T>(value: T, key: TokenKey): T => mapStrings(value, text => restoreText(text, key))

// A streamed answer arrives in pieces, so a token can be split across two of them. At most this many characters after an
// open `[` are held back while they could still be the start of a token.
const HELD_MAX = 1820
const TOKEN_PREFIX = /^\[(?:p(?:h(?:o(?:n(?:e(?::[A-Za-z0-9_-]*)?)?)?)?)?|e(?:m(?:a(?:i(?:l(?::[A-Za-z0-9_-]*)?)?)?)?)?)?$/

/** Restores the tokens of a streamed text: `push` returns what may be shown now, `flush` the rest at the end. */
export function streamRestorer(key: TokenKey) {
  let held = ''
  return {
    push(piece: string): string {
      const text = held + piece
      const open = text.lastIndexOf('[')
      const tail = open === -1 ? '' : text.slice(open)
      held = tail && tail.length <= HELD_MAX && TOKEN_PREFIX.test(tail) ? tail : ''
      return restoreText(text.slice(0, text.length - held.length), key)
    },
    flush(): string {
      const rest = held
      held = ''
      return restoreText(rest, key)
    },
  }
}
