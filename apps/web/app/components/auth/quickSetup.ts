import { ForgotPasswordInputSchema } from '@liwan/contracts'
import type { SignupSetupDraft } from '@/utils/subscription'

export const MAX_QUICK_SETUP_TEAM_EMAILS = 5

/** Parses comma, semicolon, Arabic-comma, or newline separated team emails into up to 5 deduplicated valid addresses. */
export function parseQuickSetupEmails(raw: string): string[] {
  const seen = new Set<string>()
  const valid: string[] = []
  for (const part of raw.split(/[\n,;،؛]+/)) {
    const email = part.trim().toLowerCase()
    if (!email || seen.has(email)) continue
    if (!ForgotPasswordInputSchema.safeParse({ email }).success) continue
    seen.add(email)
    valid.push(email)
    if (valid.length >= MAX_QUICK_SETUP_TEAM_EMAILS) break
  }
  return valid
}

/** Strips empty strings and empty arrays so the payload matches `signupSetupDraftSchema`. */
export function normalizeQuickSetupDraft(input: {
  company_registry?: string
  vat?: string
  city?: string
  website?: string
  team_emails?: readonly string[]
}): SignupSetupDraft {
  const draft: SignupSetupDraft = {}
  const companyRegistry = input.company_registry?.trim()
  const vat = input.vat?.trim()
  const city = input.city?.trim()
  const website = input.website?.trim()
  const teamEmails = (input.team_emails ?? [])
    .map(email => email.trim().toLowerCase())
    .filter(email => ForgotPasswordInputSchema.safeParse({ email }).success)
  const uniqueEmails = [...new Set(teamEmails)].slice(0, MAX_QUICK_SETUP_TEAM_EMAILS)
  if (companyRegistry) draft.company_registry = companyRegistry.slice(0, 64)
  if (vat) draft.vat = vat.slice(0, 32)
  if (city) draft.city = city.slice(0, 120)
  if (website) draft.website = website.slice(0, 200)
  if (uniqueEmails.length) draft.team_emails = uniqueEmails
  return draft
}

/** Merges server-saved draft fields with any overrides typed on the accept screen. */
export function mergeQuickSetupDraft(
  saved: SignupSetupDraft | null | undefined,
  local: SignupSetupDraft | null | undefined,
): SignupSetupDraft {
  const combinedEmails = [
    ...(saved?.team_emails ?? []),
    ...(local?.team_emails ?? []),
  ]
  return normalizeQuickSetupDraft({
    company_registry: local?.company_registry?.trim() || saved?.company_registry,
    vat: local?.vat?.trim() || saved?.vat,
    city: local?.city?.trim() || saved?.city,
    website: local?.website?.trim() || saved?.website,
    team_emails: combinedEmails,
  })
}

/** Builds a readable display name from an email's local part when inviting a colleague quickly. */
export function displayNameFromEmail(email: string): string {
  const local = email.split('@', 1)[0] ?? ''
  const words = local
    .replace(/[._+-]+/g, ' ')
    .trim()
    .split(/\s+/)
    .filter(Boolean)
    .map(word => word.charAt(0).toUpperCase() + word.slice(1))
  return words.join(' ') || email
}
