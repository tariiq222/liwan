import { createError } from 'h3'

/** The one error shape of the centre: `{code, message}` with a real status. The message never carries an upstream's words. */
export function fail(statusCode: number, code: string, message: string): never {
  throw createError({ statusCode, data: { code, message } })
}

export const unavailable = () => fail(503, 'service_unavailable', 'The platform service is temporarily unavailable')
export const forbidden = () => fail(403, 'forbidden', 'You do not have access to this platform action')
export const notFound = () => fail(404, 'not_found', 'Not found')
