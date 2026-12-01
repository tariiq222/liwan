import { MeSchema } from '@liwan/contracts'
import { describe, expect, it } from 'vitest'
import { createError } from '../.storybook/nuxt-shims'
import { isSchemaError } from '../app/composables/useMe'

describe('storybook nuxt-shims createError', () => {
  it('wraps a message string with Nuxt/h3 defaults', () => {
    const err = createError('something failed')
    expect(err).toBeInstanceOf(Error)
    expect(err.message).toBe('something failed')
    expect(err.statusCode).toBe(500)
    expect(err.status).toBe(500)
    expect(err.statusMessage).toBeUndefined()
    expect(err.statusText).toBeUndefined()
    expect(err.fatal).toBe(false)
    expect(err.unhandled).toBe(false)
    expect(err.__nuxt_error).toBe(true)
  })

  it('preserves statusCode/status, statusMessage/statusText, data, cause, fatal and unhandled', () => {
    const cause = new Error('root')
    const byCode = createError({
      statusCode: 502,
      statusMessage: 'invalid_response',
      data: { code: 'bad_payload' },
      cause,
      fatal: true,
      unhandled: true,
    })
    expect(byCode).toBeInstanceOf(Error)
    expect(byCode.statusCode).toBe(502)
    expect(byCode.status).toBe(502)
    expect(byCode.statusMessage).toBe('invalid_response')
    expect(byCode.statusText).toBe('invalid_response')
    expect(byCode.message).toBe('invalid_response')
    expect(byCode.data).toEqual({ code: 'bad_payload' })
    expect(byCode.cause).toBe(cause)
    expect(byCode.fatal).toBe(true)
    expect(byCode.unhandled).toBe(true)

    const byStatus = createError({ status: 403, statusText: 'Forbidden', message: 'Denied' })
    expect(byStatus.statusCode).toBe(403)
    expect(byStatus.status).toBe(403)
    expect(byStatus.statusMessage).toBe('Forbidden')
    expect(byStatus.statusText).toBe('Forbidden')
    expect(byStatus.message).toBe('Denied')
  })

  it('preserves an Error instance as cause and keeps its message, fields and stack', () => {
    const zodError = MeSchema.safeParse({ id: 2, lang: null }).error!
    const wrappedDirect = createError(zodError)
    expect(wrappedDirect).toBeInstanceOf(Error)
    expect(wrappedDirect.message).toBe(zodError.message)
    expect(wrappedDirect.cause).toBe(zodError)
    expect(wrappedDirect.stack).toBe(zodError.stack)
    expect(isSchemaError(wrappedDirect)).toBe(true)

    const wrappedTransform = createError({ statusCode: 502, statusMessage: 'invalid_response', cause: zodError })
    expect(isSchemaError(wrappedTransform)).toBe(true)

    const annotated = Object.assign(new Error('upstream down'), { statusCode: 503, statusMessage: 'Unavailable', data: { retry: 5 }, fatal: true })
    const wrappedAnnotated = createError(annotated)
    expect(wrappedAnnotated.message).toBe('upstream down')
    expect(wrappedAnnotated.statusCode).toBe(503)
    expect(wrappedAnnotated.status).toBe(503)
    expect(wrappedAnnotated.statusMessage).toBe('Unavailable')
    expect(wrappedAnnotated.data).toEqual({ retry: 5 })
    expect(wrappedAnnotated.fatal).toBe(true)
    expect(wrappedAnnotated.cause).toBe(annotated)
  })

  it('returns an existing shimmed NuxtError as-is', () => {
    const first = createError({ statusCode: 404, statusMessage: 'Not Found' })
    expect(createError(first)).toBe(first)
  })
})
