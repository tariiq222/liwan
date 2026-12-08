import { createError } from 'h3'

// A run id travels as one path segment to Odoo and the AI service: `.` or `..` would be a dot segment naming another route.
const RUN_ID = /^[A-Za-z0-9_-]{1,64}$/

export const isRunId = (value: string): boolean => RUN_ID.test(value)

/** A run id from the route, or the 404 of a run that does not exist. */
export function runIdParam(raw: string | undefined): string {
  if (!raw || !isRunId(raw)) throw createError({ statusCode: 404, data: { code: 'not_found', message: 'run not found' } })
  return raw
}
