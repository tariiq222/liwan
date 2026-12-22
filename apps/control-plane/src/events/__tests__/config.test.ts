import { describe, expect, it } from 'vitest'
import { liwanEventsConfig } from '../../config.js'

const SECRET = `whsec_${'s'.repeat(43)}`
const SOURCE = 'https://liwan.example.com'
const config = (env: Record<string, string | undefined>) => () => liwanEventsConfig(env)
/** Runs the config and returns its error message, which must never carry the secret's value. */
function failure(env: Record<string, string | undefined>): string {
  try { liwanEventsConfig(env) } catch (error) {
    const message = (error as Error).message
    for (const value of Object.values(env)) if (value) expect(message).not.toContain(value)
    return message
  }
  throw new Error('expected a configuration error')
}

describe('liwanEventsConfig', () => {
  it('is off when both keys are unset or empty', () => {
    expect(liwanEventsConfig({})).toBeUndefined()
    expect(liwanEventsConfig({ LIWAN_EVENTS_SECRET: '', LIWAN_SOURCE_URL: '' })).toBeUndefined()
  })
  it('refuses one key without the other, naming the missing key', () => {
    expect(failure({ LIWAN_EVENTS_SECRET: SECRET })).toMatch(/^LIWAN_SOURCE_URL is required/)
    expect(failure({ LIWAN_SOURCE_URL: SOURCE })).toMatch(/^LIWAN_EVENTS_SECRET is required/)
  })
  it('refuses a secret without the prefix, shorter than 32 bytes, or equal to a service key', () => {
    expect(failure({ LIWAN_EVENTS_SECRET: 's'.repeat(40), LIWAN_SOURCE_URL: SOURCE })).toMatch(/^LIWAN_EVENTS_SECRET/)
    expect(failure({ LIWAN_EVENTS_SECRET: 'whsec_short', LIWAN_SOURCE_URL: SOURCE })).toMatch(/^LIWAN_EVENTS_SECRET/)
    expect(failure({ LIWAN_EVENTS_SECRET: 'whsec_test_fixture_only_not_a_secret', LIWAN_SOURCE_URL: SOURCE })).toMatch(/^LIWAN_EVENTS_SECRET/)
    expect(failure({ LIWAN_EVENTS_SECRET: ` ${SECRET} `, LIWAN_SOURCE_URL: SOURCE })).toMatch(/^LIWAN_EVENTS_SECRET/)
    expect(failure({ LIWAN_EVENTS_SECRET: `whsec_${'s'.repeat(44)}`, LIWAN_SOURCE_URL: SOURCE })).toMatch(/^LIWAN_EVENTS_SECRET/)
    for (const key of ['CONTROL_SERVICE_KEY', 'CUSTOMER_COMMERCIAL_SERVICE_KEY', 'INTERNAL_EFFECT_KEY']) {
      expect(failure({ LIWAN_EVENTS_SECRET: SECRET, LIWAN_SOURCE_URL: SOURCE, [key]: SECRET })).toMatch(/distinct from every service key/)
    }
  })
  it('refuses a source URL that is not https, has credentials, a query or a fragment', () => {
    for (const url of ['http://liwan.example.com', 'ftp://liwan.example.com', 'not a url', 'https://user:pass@liwan.example.com', 'https://liwan.example.com/?a=1', 'https://liwan.example.com/?', 'https://liwan.example.com/#top']) {
      expect(failure({ LIWAN_EVENTS_SECRET: SECRET, LIWAN_SOURCE_URL: url })).toMatch(/^LIWAN_SOURCE_URL must be/)
    }
  })
  it('keeps the secret and a normalized source URL, allowing http on a loopback host', () => {
    expect(config({ LIWAN_EVENTS_SECRET: SECRET, LIWAN_SOURCE_URL: 'https://Liwan.Example.com/base/' })()).toEqual({ secret: SECRET, sourceUrl: 'https://liwan.example.com/base' })
    expect(config({ LIWAN_EVENTS_SECRET: SECRET, LIWAN_SOURCE_URL: SOURCE })()).toEqual({ secret: SECRET, sourceUrl: SOURCE })
    expect(config({ LIWAN_EVENTS_SECRET: SECRET, LIWAN_SOURCE_URL: 'http://127.0.0.1:8069/' })()).toEqual({ secret: SECRET, sourceUrl: 'http://127.0.0.1:8069' })
    expect(config({ LIWAN_EVENTS_SECRET: SECRET, LIWAN_SOURCE_URL: 'http://localhost:8069' })()).toEqual({ secret: SECRET, sourceUrl: 'http://localhost:8069' })
  })
})
