import { z } from 'zod'

/** The Turnstile widget settings the "find my workspace" page shows: `POST /v1/customer/public/human-check`. The marketing site's contact form carries its own site key. The secret never travels. */
export const publicHumanCheckSchema = z.strictObject({
  site_key: z.string().min(1).max(100),
  script_url: z.url(),
})
export type PublicHumanCheck = z.infer<typeof publicHumanCheckSchema>

/** Empty text from a form is "not given". */
const optionalText = (max: number) => z.string().trim().max(max).optional().transform(value => value || undefined)
const utm = optionalText(200)

/** The marketing site's contact form: `POST /api/commercial/public/contact`. Unknown fields are dropped, never stored. */
export const publicContactSchema = z.object({
  name: z.string().trim().min(1).max(120),
  email: z.string().trim().toLowerCase().pipe(z.email().max(254)),
  company: optionalText(200),
  mobile: z.string().trim().optional().transform(value => value || undefined).pipe(z.string().regex(/^\+[1-9][0-9]{7,14}$/).optional()),
  users: z.number().int().min(1).max(100_000).optional(),
  message: z.string().trim().min(1).max(2000),
  lang: z.enum(['ar', 'en']).default('ar'),
  consent: z.literal(true),
  turnstile_token: z.string().min(1).max(2048),
  utm_source: utm, utm_medium: utm, utm_campaign: utm, utm_term: utm, utm_content: utm,
})
export type PublicContact = z.infer<typeof publicContactSchema>
