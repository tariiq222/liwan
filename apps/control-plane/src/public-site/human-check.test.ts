import { describe, expect, it, vi } from 'vitest'
import { humanCheckFromEnv, turnstileVerifier } from './human-check.js'

const secret = 'secret-fixture'
const ip = '192.0.2.9'
const call = (fetcher: typeof fetch, token = 'tok') => turnstileVerifier(secret, fetcher)(token, ip)

describe('turnstileVerifier', () => {
  it('posts the secret, token and client address, and returns the verdict', async () => {
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(Response.json({ success: true }))
    await expect(call(fetcher)).resolves.toBe(true)
    const [url, init] = fetcher.mock.calls[0]!
    expect(url).toBe('https://challenges.cloudflare.com/turnstile/v0/siteverify')
    expect(JSON.parse(init!.body as string)).toEqual({ secret, response: 'tok', remoteip: ip })
    expect(init!.redirect).toBe('error')
    expect(init!.signal).toBeInstanceOf(AbortSignal)
    await expect(call(vi.fn<typeof fetch>().mockResolvedValue(Response.json({ success: false, 'error-codes': ['timeout-or-duplicate'] })))).resolves.toBe(false)
  })

  it('does not cache: the same token is sent to the verifier every time', async () => {
    const fetcher = vi.fn<typeof fetch>().mockImplementation(async () => Response.json({ success: true }))
    await call(fetcher); await call(fetcher)
    expect(fetcher).toHaveBeenCalledTimes(2)
  })

  it('fails closed on network errors, bad statuses, malformed answers and timeouts, without leaking the secret', async () => {
    const bad: Array<typeof fetch> = [
      vi.fn<typeof fetch>().mockRejectedValue(new Error(`boom ${secret}`)),
      vi.fn<typeof fetch>().mockResolvedValue(new Response('no', { status: 503 })),
      vi.fn<typeof fetch>().mockResolvedValue(new Response('not json', { status: 200 })),
      vi.fn<typeof fetch>().mockResolvedValue(Response.json({})),
    ]
    for (const fetcher of bad) await expect(call(fetcher)).rejects.toThrow(/^human_check_unavailable$/)
    vi.useFakeTimers()
    try {
      const hang: typeof fetch = (_url, init) => new Promise((_resolve, reject) => init!.signal!.addEventListener('abort', () => reject(new Error('aborted'))))
      const pending = expect(call(hang)).rejects.toThrow('human_check_unavailable')
      await vi.advanceTimersByTimeAsync(5_001)
      await pending
    } finally { vi.useRealTimers() }
  })
})

describe('human-check configuration', () => {
  const keys = { LIWAN_PUBLIC_TURNSTILE_SITE_KEY: '0x4AAAAAAAfixture', LIWAN_PUBLIC_TURNSTILE_SECRET_KEY: 'secret-fixture' }
  it('reads the site key and builds a verifier', () => {
    const settings = humanCheckFromEnv(keys)
    expect(settings.siteKey).toBe('0x4AAAAAAAfixture')
    expect(settings.scriptUrl).toBe('https://challenges.cloudflare.com/turnstile/v0/api.js')
  })

  it('refuses a missing or malformed key, which leaves the human check off', () => {
    const bad = [{}, { LIWAN_PUBLIC_TURNSTILE_SITE_KEY: keys.LIWAN_PUBLIC_TURNSTILE_SITE_KEY },
      { LIWAN_PUBLIC_TURNSTILE_SECRET_KEY: keys.LIWAN_PUBLIC_TURNSTILE_SECRET_KEY },
      { ...keys, LIWAN_PUBLIC_TURNSTILE_SITE_KEY: 'bad key!' }, { ...keys, LIWAN_PUBLIC_TURNSTILE_SECRET_KEY: ' ' }]
    for (const env of bad) expect(() => humanCheckFromEnv(env), JSON.stringify(env)).toThrow('human_check_configuration_invalid: set LIWAN_PUBLIC_TURNSTILE_SITE_KEY and LIWAN_PUBLIC_TURNSTILE_SECRET_KEY')
  })
})
