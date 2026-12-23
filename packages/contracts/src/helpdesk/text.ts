import { z } from 'zod'

// The one character rule of the Support Desk's free text, identical to the server (`serializers/intake.py`): a control
// character (Cc), a lone surrogate (Cs) and a bidirectional embedding, override or isolate (U+202A-202E, U+2066-2069) are
// refused. Joiners and directional marks (ZWJ, ZWNJ, LRM, RLM, ALM) are allowed: Arabic and emoji need them.
const FORBIDDEN = /\p{Cc}|\p{Cs}|[\u202A-\u202E\u2066-\u2069]/u
// A multi-line text keeps its line breaks and tabs.
const FORBIDDEN_MULTILINE = /(?![\n\r\t])\p{Cc}|\p{Cs}|[\u202A-\u202E\u2066-\u2069]/u

/** The code points of `value`: the server counts these, not UTF-16 units. */
const length = (value: string) => [...value].length

/** A stripped text of 1 to `max` code points under the character rule above. */
export const safeText = (max: number, { multiline = false }: { multiline?: boolean } = {}) => {
  const forbidden = multiline ? FORBIDDEN_MULTILINE : FORBIDDEN
  // The refine keeps the code-point count; `meta` carries the same bounds into the JSON schema (the OpenAPI document).
  return z.string().trim()
    .refine(value => length(value) >= 1 && length(value) <= max, `must be 1 to ${max} characters`)
    .refine(value => !forbidden.test(value), 'control or bidirectional override characters')
    .meta({ minLength: 1, maxLength: max })
}
