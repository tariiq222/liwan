import { z } from 'zod'

// Control characters, lone surrogates, and line/bidi controls rejected in one-line text
// (matches `_has_control_character` in odoo-addons/liwan_crm/serializers/intake.py and covers
// every character below U+0020 refused by tools/shared_saas_lifecycle/subscription_effect.py).
const FORBIDDEN_IN_LINE = /[\p{Cc}\p{Cs}\u2028\u2029\u202a-\u202e\u2066-\u2069]/u

/** One-line text checked before trimming: no control characters, lone surrogates, or line/bidi controls. */
export const oneLine = z.string().refine(text => !FORBIDDEN_IN_LINE.test(text))
