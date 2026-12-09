import type { H3Event } from 'h3'
import { createError } from 'h3'
import { AiCompanyNoteListSchema, AiNoteListSchema, type AiCompanyNoteList, type AiNoteList } from '@liwan/contracts'
import { callerFor, ownerFor } from './session'
import { assertTenantWritable } from './policy'
import { aiTokenKey, carriesToken, restoreValue } from './outbound'
import { forwardUpstream, odooJson, serviceFetch } from './upstream'

async function answered(response: Response): Promise<unknown> {
  if (response.status === 404) throw createError({ statusCode: 404, data: { code: 'not_found', message: 'note not found' } })
  if (response.status === 409) throw createError({ statusCode: 409, data: { code: 'company_memory_full', message: 'the company already has the most approved notes' } })
  if (!response.ok) throw createError({ statusCode: 502, data: { code: 'ai_upstream', message: `AI service status ${response.status}` } })
  return response.json()
}

/**
 * The caller's own notes. The AI service takes the owner from the service headers this server sets from the session,
 * never from the request, so one employee can neither read nor delete another's. Odoo first confirms the caller may use
 * the assistant (the tools route forwards its 403), which a read-only tenant keeps; deleting is a change of the tenant's
 * data, refused while Odoo says the tenant is read-only (403 `tenant_read_only`).
 */
export async function ownNotes(event: H3Event, method: 'GET' | 'DELETE', path = '/v1/memory'): Promise<AiNoteList> {
  const allowed = await odooJson(event, 'GET', '/api/v1/ai/tools')
  if (allowed.status !== 200) forwardUpstream(allowed)
  const caller = await callerFor(event)
  if (method === 'DELETE') assertTenantWritable(caller)
  const owner = caller.owner
  // Before the call: a server without its token key refuses the request rather than deleting and then failing.
  const key = aiTokenKey(event, owner)
  // A note the assistant wrote from a conversation can carry that owner's tokens: their own page shows the real values.
  return restoreValue(AiNoteListSchema.parse(await answered(await serviceFetch(event, method, path, owner))), key)
}

/**
 * The current company's notes, for a settings manager of that company: Odoo names the company it authorized, and only
 * that company's notes are read, approved or deleted. Reading asks Odoo with a GET, which a read-only tenant keeps;
 * approving or deleting asks with the POST Odoo gates as a write.
 */
export async function companyNotes(event: H3Event, method: 'GET' | 'POST' | 'DELETE', suffix = ''): Promise<AiCompanyNoteList> {
  const allowed = method === 'GET'
    ? await odooJson(event, 'GET', '/api/v1/ai/company-memory/authorize')
    : await odooJson(event, 'POST', '/api/v1/ai/company-memory/authorize', { body: {} })
  if (allowed.status !== 200) forwardUpstream(allowed)
  const { company_id: company } = allowed.body as { company_id: number }
  const response = await serviceFetch(event, method, `/v1/company-memory/${company}${suffix}`, await ownerFor(event))
  return AiCompanyNoteListSchema.parse(await answered(response))
}

/**
 * Approves a proposed company note, unless it carries a token (422 `company_note_personal_value`): a token restores only for
 * the user who proposed the note, so every colleague's assistant would be given, and show, unreadable text.
 */
export async function approveCompanyNote(event: H3Event, id: number): Promise<AiCompanyNoteList> {
  const { items } = await companyNotes(event, 'GET')
  if (items.some(note => note.id === id && carriesToken(note.content))) {
    throw createError({ statusCode: 422, data: { code: 'company_note_personal_value', message: 'a company note cannot hold a phone number or an email' } })
  }
  return companyNotes(event, 'POST', `/${id}/approve`)
}

/** A note id from the route, or a 422: only digits reach the service path. */
export function noteId(raw: string | undefined): number {
  const id = Number(raw)
  if (!raw || !/^[1-9][0-9]{0,17}$/.test(raw) || !Number.isSafeInteger(id)) throw createError({ statusCode: 422, data: { code: 'invalid', message: 'invalid note id', field: 'id' } })
  return id
}
