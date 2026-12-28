import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { demoSmsFromEnv } from '../sms.js'

const mobile = '+966590000001'
const code = '042917'
const key = 'fixture-authentica-key'
const service = `VA${'1'.repeat(32)}`
const twilioKey = `SK${'2'.repeat(32)}`
const secret = 'fixture-twilio-secret'
const primary = { LIWAN_AUTHENTICA_API_KEY: key, LIWAN_AUTHENTICA_TEMPLATE_ID: '42' }
const backup = { LIWAN_TWILIO_VERIFY_SERVICE_SID: service, LIWAN_TWILIO_VERIFY_API_KEY_SID: twilioKey, LIWAN_TWILIO_VERIFY_API_KEY_SECRET: secret }
const authentica = 'https://api.authentica.sa/api/v2/send-otp'
const balanceUrl = 'https://api.authentica.sa/api/v2/balance'
const twilio = `https://verify.twilio.com/v2/Services/${service}/Verifications`
const reply = (status: number, body: unknown = {}) => new Response(typeof body === 'string' ? body : JSON.stringify(body), { status })
const pending = (changes: Record<string, unknown> = {}) => reply(201, { sid: `VE${'3'.repeat(32)}`, service_sid: service, to: mobile, channel: 'sms', status: 'pending', ...changes })
const exhausted = (balance: unknown = 0) => reply(200, { success: true, data: { balance } })
const transportError = (code: string) => Object.assign(new TypeError(`quoted ${key} ${mobile} ${secret}`), { cause: { code } })

describe('demo SMS operator transport', () => {
  let send: ReturnType<typeof vi.fn<typeof fetch>>
  beforeEach(() => { send = vi.fn<typeof fetch>(); vi.stubGlobal('fetch', send) })
  afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })
  const deliver = (env: NodeJS.ProcessEnv = { ...primary, ...backup }, destination = mobile, otp = code) => {
    const sender = demoSmsFromEnv(env)
    expect(sender).toBeTypeOf('function')
    return sender!(destination, otp)
  }

  it('fails closed without a complete primary even when the backup is configured', () => {
    for (const env of [{}, backup, { LIWAN_AUTHENTICA_API_KEY: key }, { ...primary, LIWAN_AUTHENTICA_TEMPLATE_ID: '42x' }, { ...primary, LIWAN_AUTHENTICA_TEMPLATE_ID: '٤٢' }]) {
      expect(demoSmsFromEnv(env)).toBeUndefined()
    }
    expect(send).not.toHaveBeenCalled()
  })

  it('posts the generated code once to Authentica with the existing operator headers', async () => {
    send.mockResolvedValue(reply(200, { success: true }))
    expect(await deliver({ ...primary, LIWAN_AUTHENTICA_TEMPLATE_ID: ' 42 ' })).toBe(true)
    expect(send).toHaveBeenCalledOnce()
    const [url, init] = send.mock.calls[0]!
    expect(url).toBe(authentica)
    expect(init).toMatchObject({ method: 'POST', redirect: 'manual', headers: { 'X-Authorization': key, Accept: 'application/json', 'Content-Type': 'application/json' } })
    expect(JSON.parse(init!.body as string)).toEqual({ method: 'sms', phone: mobile, otp: code, template_id: 42 })
    expect(init!.signal).toBeInstanceOf(AbortSignal)
  })

  it.each([
    [mobile, '12345'], [mobile, '1234567'], [mobile, '١٢٣٤٥٦'], [mobile, '123456\n'],
    ['0590000001', code], ['+015550000001', code], [`${mobile}\n`, code],
    ['+966490000001', code], ['+96659000001', code], ['+9665900000012', code],
    ['+1234567', code], ['+1234567890123456', code], ['+1 5550000001', code],
  ])('refuses an invalid destination/code before sending: %s %s', async (destination, otp) => {
    expect(await deliver(undefined, destination, otp)).toBe(false)
    expect(send).not.toHaveBeenCalled()
  })

  it.each(['+15550000001', '+447700900123', '+12345678', '+123456789012345'])('sends the same code to a normalized international mobile through Authentica: %s', async destination => {
    send.mockResolvedValueOnce(reply(200, { success: true }))
    expect(await deliver(undefined, destination)).toBe(true)
    expect(send).toHaveBeenCalledOnce()
    expect(send.mock.calls[0]![0]).toBe(authentica)
    expect(JSON.parse(send.mock.calls[0]![1]!.body as string)).toEqual({ method: 'sms', phone: destination, otp: code, template_id: 42 })
  })

  it.each([401, 503])('does not query balance or send a Saudi-only backup for an international number on HTTP %s', async status => {
    send.mockResolvedValueOnce(reply(status)).mockResolvedValueOnce(exhausted()).mockResolvedValueOnce(pending())
    expect(await deliver(undefined, '+447700900123')).toBe(false)
    expect(send.mock.calls.map(([url]) => url)).toEqual([authentica])
  })

  it('does not send the Saudi-only backup for an international number on network failure', async () => {
    send.mockRejectedValueOnce(transportError('ETIMEDOUT')).mockResolvedValueOnce(pending())
    expect(await deliver(undefined, '+15550000001')).toBe(false)
    expect(send.mock.calls.map(([url]) => url)).toEqual([authentica])
  })

  it.each([422, 429])('does not bypass a final Authentica %s refusal with a balance read or fallback', async status => {
    send.mockResolvedValue(reply(status, { success: false, message: `${key} ${mobile}` }))
    expect(await deliver()).toBe(false)
    expect(send).toHaveBeenCalledOnce()
  })

  it.each([408, 500, 503])('uses the configured backup on an HTTP %s outage, with the same code', async status => {
    send.mockResolvedValueOnce(reply(status)).mockResolvedValueOnce(pending())
    expect(await deliver()).toBe(true)
    expect(send.mock.calls.map(([url]) => url)).toEqual([authentica, twilio])
    const init = send.mock.calls[1]![1]!
    expect(init).toMatchObject({ method: 'POST', redirect: 'manual', headers: { Authorization: `Basic ${Buffer.from(`${twilioKey}:${secret}`).toString('base64')}`, Accept: 'application/json' } })
    expect(Object.fromEntries(new URLSearchParams(init.body as string))).toEqual({ To: mobile, Channel: 'sms', CustomCode: code, Locale: 'ar' })
  })

  it.each(['ETIMEDOUT', 'UND_ERR_HEADERS_TIMEOUT', 'ECONNRESET', 'ECONNREFUSED', 'ENOTFOUND'])('uses the backup once on a %s transport outage', async fault => {
    send.mockRejectedValueOnce(transportError(fault)).mockResolvedValueOnce(pending())
    expect(await deliver()).toBe(true)
    expect(send).toHaveBeenCalledTimes(2)
  })

  it.each(['CERT_HAS_EXPIRED', 'DEPTH_ZERO_SELF_SIGNED_CERT', 'ERR_TLS_CERT_ALTNAME_INVALID', 'UNABLE_TO_VERIFY_LEAF_SIGNATURE'])('never converts a %s TLS failure into an alternate send', async fault => {
    send.mockRejectedValue(transportError(fault))
    expect(await deliver()).toBe(false)
    expect(send).toHaveBeenCalledOnce()
  })

  it('does not treat an invalid request configuration as a provider outage', async () => {
    send.mockRejectedValueOnce(new TypeError(`Invalid header ${key}`)).mockResolvedValueOnce(pending())
    expect(await deliver()).toBe(false)
    expect(send).toHaveBeenCalledOnce()
  })

  it.each(['UND_ERR_BODY_TIMEOUT', 'UND_ERR_SOCKET'])('uses the backup if a primary acknowledgement body fails with %s', async fault => {
    const body = new ReadableStream({ start(control) { control.error(transportError(fault)) } })
    send.mockResolvedValueOnce(new Response(body)).mockResolvedValueOnce(pending())
    expect(await deliver()).toBe(true)
    expect(send).toHaveBeenCalledTimes(2)
  })

  it('does not bypass a TLS error reading the primary response body', async () => {
    const body = new ReadableStream({ start(control) { control.error(transportError('CERT_HAS_EXPIRED')) } })
    send.mockResolvedValueOnce(new Response(body)).mockResolvedValueOnce(pending())
    expect(await deliver()).toBe(false)
    expect(send).toHaveBeenCalledOnce()
  })

  it('only uses a backup after a refusal when the balance is confirmed exhausted', async () => {
    send.mockResolvedValueOnce(reply(401)).mockResolvedValueOnce(exhausted()).mockResolvedValueOnce(pending())
    expect(await deliver()).toBe(true)
    expect(send.mock.calls.map(([url]) => url)).toEqual([authentica, balanceUrl, twilio])
    expect(send.mock.calls[1]![1]).toMatchObject({ method: 'GET', redirect: 'manual', headers: { 'X-Authorization': key, Accept: 'application/json' } })
  })

  it.each([{}, null, [], { success: false }, { success: 'true' }, 'invalid json'])('never accepts malformed primary acknowledgement %j', async body => {
    send.mockResolvedValueOnce(reply(200, body)).mockResolvedValueOnce(exhausted(2))
    expect(await deliver()).toBe(false)
    expect(send.mock.calls.map(([url]) => url)).toEqual([authentica, balanceUrl])
  })

  it.each([0, -1])('may recover a malformed primary acknowledgement only with confirmed empty balance %s', async balance => {
    send.mockResolvedValueOnce(reply(200, 'not json')).mockResolvedValueOnce(exhausted(balance)).mockResolvedValueOnce(pending())
    expect(await deliver()).toBe(true)
  })

  it.each([1, '0', false, null, undefined])('does not infer exhaustion from balance %j', async balance => {
    send.mockResolvedValueOnce(reply(402)).mockResolvedValueOnce(reply(200, { success: true, data: { balance } }))
    expect(await deliver()).toBe(false)
    expect(send).toHaveBeenCalledTimes(2)
  })

  it.each([reply(500), reply(200, { success: false, data: { balance: 0 } }), reply(200, 'not json'), reply(302)])('fails closed when the balance is unavailable or unconfirmed', async response => {
    send.mockResolvedValueOnce(reply(403)).mockResolvedValueOnce(response)
    expect(await deliver()).toBe(false)
    expect(send).toHaveBeenCalledTimes(2)
  })

  it('does not inspect the balance without a complete dedicated backup configuration', async () => {
    send.mockImplementation(async () => reply(401))
    for (const config of [{}, { ...backup, LIWAN_TWILIO_VERIFY_API_KEY_SECRET: 'REPLACE_WITH_SECRET' }, { ...backup, LIWAN_TWILIO_VERIFY_SERVICE_SID: 'VA-invalid' }, { ...backup, LIWAN_TWILIO_VERIFY_API_KEY_SID: 'AC' + '2'.repeat(32) }, { ...backup, LIWAN_TWILIO_VERIFY_API_KEY_SECRET: 'bad\nsecret' }]) {
      expect(await deliver({ ...primary, ...config })).toBe(false)
    }
    expect(send).toHaveBeenCalledTimes(5)
  })

  it.each([{ status: 'approved' }, { sid: 'VE-invalid' }, { service_sid: `VA${'9'.repeat(32)}` }, { to: '+966590000002' }, { channel: 'whatsapp' }])('rejects a backup acknowledgement that does not match this delivery: %j', async changes => {
    send.mockResolvedValueOnce(reply(503)).mockResolvedValueOnce(pending(changes))
    expect(await deliver()).toBe(false)
    expect(send).toHaveBeenCalledTimes(2)
  })

  it.each([reply(302), reply(429), reply(500), reply(200, 'not json')])('never retries a failed backup', async response => {
    send.mockResolvedValueOnce(reply(503)).mockResolvedValueOnce(response)
    expect(await deliver()).toBe(false)
    expect(send).toHaveBeenCalledTimes(2)
  })

  it('cancels redirect bodies without reading them or following the location', async () => {
    let read = false
    let cancelled = false
    const body = new ReadableStream({ pull() { read = true }, cancel() { cancelled = true } }, { highWaterMark: 0 })
    send.mockResolvedValue(new Response(body, { status: 302, headers: { location: 'https://unexpected.example.com' } }))
    expect(await deliver(primary)).toBe(false)
    expect(send).toHaveBeenCalledOnce()
    expect(read).toBe(false)
    expect(cancelled).toBe(true)
  })

  it('keeps a final refusal final even if cancelling its body fails', async () => {
    const body = new ReadableStream({ cancel() { throw transportError('ECONNRESET') } }, { highWaterMark: 0 })
    send.mockResolvedValueOnce(new Response(body, { status: 429 })).mockResolvedValueOnce(pending())
    expect(await deliver()).toBe(false)
    expect(send).toHaveBeenCalledOnce()
  })

  it('refuses a backup secret with a trailing newline', async () => {
    send.mockResolvedValueOnce(reply(503)).mockResolvedValueOnce(pending())
    expect(await deliver({ ...primary, ...backup, LIWAN_TWILIO_VERIFY_API_KEY_SECRET: `${secret}\n` })).toBe(false)
    expect(send).toHaveBeenCalledOnce()
  })

  it('bounds each send at 8 seconds and a balance read at 3 seconds', async () => {
    vi.useFakeTimers()
    vi.spyOn(AbortSignal, 'timeout').mockImplementation(ms => {
      const control = new AbortController()
      setTimeout(() => control.abort(new DOMException('expired', 'TimeoutError')), ms)
      return control.signal
    })
    send.mockImplementation(async (_url, init) => new Promise((_resolve, reject) => init!.signal!.addEventListener('abort', () => reject(init!.signal!.reason), { once: true })))
    try {
      const result = deliver()
      await vi.advanceTimersByTimeAsync(7_999)
      expect(send).toHaveBeenCalledOnce()
      await vi.advanceTimersByTimeAsync(1)
      expect(send).toHaveBeenCalledTimes(2)
      await vi.advanceTimersByTimeAsync(8_000)
      expect(await result).toBe(false)
      send.mockReset().mockResolvedValueOnce(reply(402)).mockImplementation(async (_url, init) => new Promise((_resolve, reject) => init!.signal!.addEventListener('abort', () => reject(init!.signal!.reason), { once: true })))
      const refused = deliver()
      await vi.advanceTimersByTimeAsync(3_000)
      expect(await refused).toBe(false)
      expect(send).toHaveBeenCalledTimes(2)
    } finally { vi.useRealTimers() }
  })

  it('returns only a boolean and logs no key, code, recipient or raw provider errors', async () => {
    const errorLog = vi.spyOn(console, 'error').mockImplementation(() => {})
    const warningLog = vi.spyOn(console, 'warn').mockImplementation(() => {})
    send.mockRejectedValue(transportError('CERT_HAS_EXPIRED'))
    expect(await deliver()).toBe(false)
    send.mockResolvedValue(reply(429, { error: `${key} ${mobile} ${code} ${secret}` }))
    expect(await deliver()).toBe(false)
    const logs = JSON.stringify([...errorLog.mock.calls, ...warningLog.mock.calls])
    for (const value of [key, mobile, code, secret]) expect(logs).not.toContain(value)
  })
})
