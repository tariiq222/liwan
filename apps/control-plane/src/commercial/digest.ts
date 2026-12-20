import { createHash } from 'node:crypto'
import { canonicalJson } from '@liwan/commercial-contracts'

/** The SHA-256 of a value's canonical JSON. */
export const digestOf = (value: unknown) => createHash('sha256').update(canonicalJson(value)).digest('hex')
