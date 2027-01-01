import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest'
import { discoverLocaleFiles } from '@liwan/ui/i18n/localeFiles'
import { ApiError } from '../useApi'
import { useApi } from '../useApi'
import arCommon from '../../../i18n/locales/ar/common.json'
import enCommon from '../../../i18n/locales/en/common.json'
import arOffboarding from '../../../i18n/locales/ar/hr-offboarding.json'

// `me` is not loaded unless a test states it.
beforeEach(() => vi.stubGlobal('useNuxtData', () => ({ data: { value: null } })))

describe('useApi', () => {
  beforeEach(() => {
    vi.stubGlobal('useI18n', () => ({ t: (key: string) => key, te: (key: string) => key.startsWith('errors.api'), locale: { value: 'ar' } }))
  })
  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    delete (globalThis as any).$fetch
    delete (globalThis as any).useRequestHeaders
  })

  it('preserves numeric structured error details on ApiError', async () => {
    ;(globalThis as any).useRequestHeaders = vi.fn().mockReturnValue({})
    ;(globalThis as any).$fetch = vi.fn().mockRejectedValue({
      statusCode: 422,
      data: {
        code: 'department_in_use',
        message: 'x',
        details: { employees: 1, children: 0, documents: 2 },
      },
    })

    const { $api } = useApi()
    const error = await $api('/api/v1/hr/departments/1', { method: 'DELETE' }).catch((value) => value)
    const apiError = error as ApiError
    expect(apiError).toBeInstanceOf(ApiError)
    expect(apiError).toMatchObject({ status: 422, code: 'department_in_use', message: 'errors.api.invalid', })
    expect(apiError.details).toEqual({ employees: 1, children: 0, documents: 2 })
  })
})

describe('useApi download', () => {
  beforeEach(() => {
    vi.stubGlobal('useI18n', () => ({ t: (key: string) => key, te: (key: string) => key.startsWith('errors.api'), locale: { value: 'ar' } }))
    ;(globalThis as any).useRequestHeaders = vi.fn().mockReturnValue({})
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    delete (globalThis as any).$fetch
    delete (globalThis as any).useRequestHeaders
  })

  it('returns the blob and the file name the server chose', async () => {
    const blob = new Blob(['a,b'])
    ;(globalThis as any).$fetch = Object.assign(vi.fn(), {
      raw: vi.fn().mockResolvedValue({ _data: blob, headers: new Headers({ 'content-disposition': 'attachment; filename="salaries-2026-10.csv"' }) }),
    })
    const { $download } = useApi()
    await expect($download('/api/v1/hr/payroll/runs/1/bank-file', { method: 'POST', body: { profile_id: 1 } })).resolves.toEqual({ blob, filename: 'salaries-2026-10.csv' })
    expect((globalThis as any).$fetch.raw).toHaveBeenCalledWith('/api/v1/hr/payroll/runs/1/bank-file', expect.objectContaining({ method: 'POST', body: { profile_id: 1 }, retry: 0 }))
  })

  it('reads the structured refusal out of a blob body', async () => {
    const data = new Blob([JSON.stringify({ code: 'missing_iban', message: 'x', details: { employee_ids: [4] } })])
    ;(globalThis as any).$fetch = Object.assign(vi.fn(), { raw: vi.fn().mockRejectedValue({ statusCode: 422, data }) })
    const { $download } = useApi()
    const error = await $download('/api/v1/hr/payroll/runs/1/bank-file', { method: 'POST', body: { profile_id: 1 } }).catch(value => value)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status: 422, code: 'missing_iban', details: { employee_ids: [4] } })
  })
})

const quotaMessages = {
  'errors.planQuota.branches': 'بلغت الحد المسموح للفروع في باقتك.',
  'errors.planQuota.users': 'بلغت الحد المسموح للمستخدمين في باقتك.',
  'errors.planQuota.projects': 'بلغت الحد المسموح للمشاريع في باقتك.',
  'errors.planQuota.storage': 'بلغت سعة المرفقات المسموح بها في باقتك.',
  'errors.planQuota.generic': 'بلغت حد الاستخدام المسموح به في باقتك.',
}

describe('structured plan quota presentation', () => {
  afterEach(() => vi.unstubAllGlobals())

  it.each([
    ['branches.extra_limit', 'branches'],
    ['users.limit', 'users'],
    ['projects.max_projects', 'projects'],
    ['storage.limit_mb', 'storage'],
    ['unknown.limit', 'generic'],
    [undefined, 'generic'],
  ])('translates %s and preserves structured metadata', async (limitKey, messageKey) => {
    const t = vi.fn((key: string) => quotaMessages[key as keyof typeof quotaMessages])
    vi.stubGlobal('useI18n', () => ({ t }))
    const details = { reason: 'limit', limit_key: limitKey, current: 4, ceiling: 4 }
    vi.stubGlobal('$fetch', vi.fn().mockRejectedValue({ statusCode: 403, data: { code: 'feature_not_included', message: 'this limit has been reached', field: 'project_id', details } }))
    const error = await useApi().$api('/api/v1/projects', { method: 'POST' }).catch(value => value)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status: 403, code: 'feature_not_included', field: 'project_id', details, message: quotaMessages[`errors.planQuota.${messageKey}` as keyof typeof quotaMessages] })
    expect(t).toHaveBeenCalledWith(`errors.planQuota.${messageKey}`)
  })

  it.each([
    ['feature_not_included', { reason: 'module', limit_key: 'users.limit' }],
    ['feature_not_included', undefined],
    ['forbidden', { reason: 'limit', limit_key: 'users.limit' }],
  ])('does not use the quota text for %s %j', async (code, details) => {
    const t = vi.fn((key: string) => key)
    vi.stubGlobal('useI18n', () => ({ t, te: (key: string) => key.startsWith('errors.api'), locale: { value: 'ar' } }))
    vi.stubGlobal('$fetch', vi.fn().mockRejectedValue({ statusCode: 403, data: { code, message: 'Original message', details } }))
    const error = await useApi().$api('/api/v1/projects').catch(value => value)
    expect(error).toMatchObject({ status: 403, code, message: 'errors.api.forbidden', details })
    expect(t).not.toHaveBeenCalledWith(expect.stringContaining('planQuota'))
  })

  it('does not wrap a Zod contract error', async () => {
    vi.stubGlobal('useI18n', () => ({ t: vi.fn() }))
    const error = Object.assign(new Error('contract mismatch'), { name: 'ZodError' })
    vi.stubGlobal('$fetch', vi.fn().mockRejectedValue(error))
    await expect(useApi().$api('/api/v1/projects')).rejects.toBe(error)
  })
})

describe('interrupted writes', () => {
  afterEach(() => vi.unstubAllGlobals())
  it('states an unknown write outcome and explicitly disables transport retries', async () => {
    vi.stubGlobal('useI18n', () => ({ t: (key: string) => key, te: (key: string) => key.startsWith('errors.api'), locale: { value: 'ar' } }))
    const fetch = vi.fn().mockRejectedValue(new Error('connection failed'))
    vi.stubGlobal('$fetch', fetch)
    await expect(useApi().$api('/api/v1/tasks', { method: 'POST', body: { name: 'draft' } })).rejects.toMatchObject({ status: 0, message: 'errors.saveUncertain' })
    expect(fetch.mock.calls[0]?.[1]).toMatchObject({ retry: 0 })
  })
})

describe('localized server refusals', () => {
  const ar: Record<string, string> = {
    'errors.api.invalid': 'تعذّر الحفظ لأن بعض البيانات غير صحيحة.',
    'errors.api.notFound': 'العنصر غير موجود أو حُذف.',
    'errors.api.unavailable': 'الخدمة غير متاحة الآن.',
    'errors.codes.stale_write': 'تغيّرت البيانات.',
    'errors.codes.tenant_read_only': 'الاشتراك في وضع القراءة فقط.',
    'errors.reasons.self_chat': 'لا يمكنك بدء محادثة مع نفسك.',
    'errors.generic': 'حدث خطأ غير متوقع',
  }
  let locale = 'ar'
  const fail = async (statusCode: number, data: unknown) => {
    vi.stubGlobal('useI18n', () => ({ t: (key: string) => ar[key] ?? key, te: (key: string) => key in ar, locale: { value: locale } }))
    vi.stubGlobal('$fetch', vi.fn().mockRejectedValue({ statusCode, data }))
    return useApi().$api('/api/v1/chat/channels', { method: 'POST' }).catch(value => value) as Promise<ApiError>
  }
  afterEach(() => { locale = 'ar'; vi.unstubAllGlobals() })

  it('never surfaces an English server message under the Arabic UI', async () => {
    const error = await fail(422, { code: 'invalid', message: 'cannot chat with yourself', field: 'partner_id' })
    expect(error.message).toBe(ar['errors.api.invalid'])
    expect(error.field).toBe('partner_id')
  })

  it.each([
    [404, 'not_found', 'errors.api.notFound'],
    [503, 'pdf_unavailable_x', 'errors.api.unavailable'],
    [422, 'some_business_rule', 'errors.api.invalid'],
    [409, 'stale_write', 'errors.codes.stale_write'],
    [403, 'tenant_read_only', 'errors.codes.tenant_read_only'],
    [418, 'teapot', 'errors.generic'],
  ])('maps %s %s to %s', async (status, code, key) => {
    const error = await fail(status, { code, message: 'English text' })
    expect(error.message).toBe(ar[key])
  })

  it('prefers details.reason when its locale key exists', async () => {
    expect((await fail(422, { code: 'invalid', message: 'x', details: { reason: 'self_chat' } })).message).toBe(ar['errors.reasons.self_chat'])
    expect((await fail(422, { code: 'invalid', message: 'x', details: { reason: 'unknown_reason' } })).message).toBe(ar['errors.api.invalid'])
  })

  // What the server refuses someone who cannot do the customer's work with (vendor support among them), and a new online
  // order that could not be invoiced, in the texts the application merges: a reason lives in one namespace alone, or the
  // later file would silently win.
  it.each([
    'crm_agent_not_eligible', 'crm_meeting_person_not_eligible', 'helpdesk_person_not_eligible', 'telephony_user_not_eligible',
    'zatca_not_linked', 'tax_invoicing_needs_finance',
  ])('words %s once in both languages', async (reason) => {
    const localesDir = fileURLToPath(new URL('../../../i18n/locales', import.meta.url))
    for (const [language, files] of Object.entries(discoverLocaleFiles(localesDir))) {
      const defined = files
        .map(file => JSON.parse(readFileSync(join(localesDir, file), 'utf8')).errors?.reasons?.[reason] as string | undefined)
        .filter(text => text !== undefined)
      expect(defined, `${language} ${reason}`).toHaveLength(1)
      const key = `errors.reasons.${reason}`
      vi.stubGlobal('useI18n', () => ({ t: (asked: string) => (asked === key ? defined[0] : asked), te: (asked: string) => asked === key, locale: { value: language } }))
      vi.stubGlobal('$fetch', vi.fn().mockRejectedValue({ statusCode: 422, data: { code: 'invalid', message: 'English text', details: { reason } } }))
      const error = await useApi().$api('/api/v1/crm/settings', { method: 'PATCH' }).catch(value => value) as ApiError
      expect(error.message).toBe(defined[0])
      expect(/[\u0600-\u06FF]/.test(error.message)).toBe(language === 'ar')
    }
  })

  it('shows why support may not record a departure, over the text of the code', async () => {
    ar['errors.codes.support_cannot_decide'] = arCommon.errors.codes.support_cannot_decide
    ar['errors.reasons.departure_needs_customer_hr'] = arOffboarding.errors.reasons.departure_needs_customer_hr
    const error = await fail(403, { code: 'support_cannot_decide', message: 'x', details: { reason: 'departure_needs_customer_hr' } })
    expect(error.message).toBe(arOffboarding.errors.reasons.departure_needs_customer_hr)
  })

  it('says why no payment of an order that cannot be confirmed is offered', async () => {
    ar['errors.codes.order_held'] = arCommon.errors.codes.order_held
    const error = await fail(422, { code: 'order_held', message: 'This order cannot be confirmed now, so no payment of it is taken.' })
    expect(error.message).toBe(arCommon.errors.codes.order_held)
    expect(enCommon.errors.codes.order_held).toBeTruthy()
  })

  it('shows a server message already written in the UI language', async () => {
    expect((await fail(422, { code: 'invalid', message: 'الاسم مستخدم من قبل', field: 'name' })).message).toBe('الاسم مستخدم من قبل')
    locale = 'en'
    expect((await fail(422, { code: 'invalid', message: 'Name already used' })).message).toBe('Name already used')
    expect((await fail(422, { code: 'invalid', message: 'الاسم مستخدم' })).message).toBe(ar['errors.api.invalid'])
  })

  it('leaves a non-JSON failure untouched', async () => {
    vi.stubGlobal('useI18n', () => ({ t: (key: string) => ar[key] ?? key, te: (key: string) => key.startsWith('errors.api'), locale: { value: 'ar' } }))
    vi.stubGlobal('$fetch', vi.fn().mockRejectedValue({ statusCode: 502, message: 'Bad Gateway', data: '<html>' }))
    const error = await useApi().$api('/api/v1/chat/channels').catch(value => value)
    expect(error).toMatchObject({ status: 502, code: 'http_error', message: 'Bad Gateway' })
  })
})

describe('useApi session end', () => {
  beforeEach(() => {
    vi.resetModules()
    vi.stubGlobal('window', {})
    vi.stubGlobal('useI18n', () => ({ t: (key: string) => key, te: () => false, locale: { value: 'ar' } }))
    ;(globalThis as any).useRequestHeaders = vi.fn().mockReturnValue({})
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    delete (globalThis as any).$fetch
    delete (globalThis as any).useRequestHeaders
  })

  it('reports the suspension once and reads every later session refusal as the suspension', async () => {
    const { useApi: freshUseApi } = await import('../useApi')
    const { onSessionEnd } = await import('../../utils/tenantSuspension')
    const listener = vi.fn()
    onSessionEnd(listener)
    ;(globalThis as any).$fetch = vi.fn()
      .mockRejectedValueOnce({ statusCode: 403, data: { code: 'tenant_suspended', message: 'this tenant is suspended' } })
      .mockRejectedValueOnce({ statusCode: 401, data: { data: { code: 'session_required', message: 'A valid session is required.' } } })
      .mockRejectedValueOnce({ statusCode: 404, data: { code: 'not_found', message: 'x' } })
    const { $api } = freshUseApi()
    const first = await $api('/api/v1/projects').catch(value => value)
    const second = await $api('/api/v1/tasks').catch(value => value)
    const unrelated = await $api('/api/v1/tasks/9').catch(value => value)
    expect(first).toMatchObject({ status: 403, code: 'tenant_suspended', message: 'errors.codes.tenant_suspended' })
    expect(second).toMatchObject({ status: 403, code: 'tenant_suspended', message: 'errors.codes.tenant_suspended' })
    expect(unrelated).toMatchObject({ status: 404, code: 'not_found' })
    expect(listener).toHaveBeenCalledTimes(1)
  })

  it('reports an expired demo once, and reads a later 401 as the same reason', async () => {
    const { useApi: freshUseApi } = await import('../useApi')
    const { onSessionEnd } = await import('../../utils/tenantSuspension')
    const listener = vi.fn()
    onSessionEnd(listener)
    ;(globalThis as any).$fetch = vi.fn()
      .mockRejectedValueOnce({ statusCode: 403, data: { code: 'demo_expired', message: 'this demo has expired' } })
      .mockRejectedValueOnce({ statusCode: 401, data: { code: 'unauthorized', message: 'A valid session is required.' } })
    const { $api } = freshUseApi()
    const first = await $api('/api/v1/projects').catch(value => value)
    const second = await $api('/api/v1/tasks').catch(value => value)
    for (const refusal of [first, second]) expect(refusal).toMatchObject({ status: 403, code: 'demo_expired', message: 'errors.codes.demo_expired' })
    expect(listener).toHaveBeenCalledTimes(1)
    expect(listener).toHaveBeenCalledWith('demo_expired')
  })

  it('detects a first suspension that the Nitro admission wraps in its H3 envelope', async () => {
    const { useApi: freshUseApi } = await import('../useApi')
    const { onSessionEnd } = await import('../../utils/tenantSuspension')
    const listener = vi.fn()
    onSessionEnd(listener)
    ;(globalThis as any).$fetch = vi.fn().mockRejectedValueOnce({
      statusCode: 403,
      data: { statusCode: 403, statusMessage: 'Forbidden', data: { code: 'tenant_suspended', message: 'This tenant is suspended.' } },
    })
    const { $api } = freshUseApi()
    const refusal = await $api('/api/v1/projects').catch(value => value)
    expect(refusal).toMatchObject({ status: 403, code: 'tenant_suspended', message: 'errors.codes.tenant_suspended' })
    expect(listener).toHaveBeenCalledTimes(1)
  })
})

describe('useApi expected company header', () => {
  const nuxtMe = (company: number | null) => vi.stubGlobal('useNuxtData', () => ({ data: { value: company === null ? null : { company: { id: company } } } }))
  beforeEach(() => {
    vi.stubGlobal('useI18n', () => ({ t: (key: string) => key, te: () => false, locale: { value: 'ar' } }))
    ;(globalThis as any).useRequestHeaders = vi.fn().mockReturnValue({})
    ;(globalThis as any).$fetch = Object.assign(vi.fn().mockResolvedValue({}), {
      raw: vi.fn().mockResolvedValue({ _data: new Blob(), headers: new Headers() }),
    })
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    delete (globalThis as any).$fetch
    delete (globalThis as any).useRequestHeaders
  })

  it('states the loaded company on $api and $download', async () => {
    nuxtMe(5)
    const { $api, $download } = useApi()
    await $api('/api/v1/hr/leave/types')
    await $download('/api/v1/finance/export')
    expect((globalThis as any).$fetch.mock.calls[0][1].headers).toMatchObject({ 'X-Liwan-Expected-Company-Id': '5' })
    expect((globalThis as any).$fetch.raw.mock.calls[0][1].headers).toMatchObject({ 'X-Liwan-Expected-Company-Id': '5' })
  })

  it.each(['/api/ai/memory', '/api/ai/company-memory/12/approve', '/api/ai/config/key', '/api/ai/runs'])('states the loaded company on AI BFF route %s', async (path) => {
    nuxtMe(5)
    await useApi().$api(path)
    expect((globalThis as any).$fetch.mock.calls[0][1].headers).toEqual({ 'X-Liwan-Expected-Company-Id': '5' })
  })

  it.each([
    'https://elsewhere.example/api/ai/memory', '//elsewhere.example/api/ai/memory',
    '/api/ai/../v1/me', '/api/ai/./memory', '/api/ai//memory', '/api/ai/%2e%2e/memory',
    '/api/ai/memory?secret=x', '/api/ai/memory#x', '/api/aiX/memory', '/api/ai/\\memory',
    '/api/ai/memory%3Fsecret=x', '/api/other/memory',
  ])('forwards no identity to unsafe or unowned route %s', async (path) => {
    nuxtMe(5)
    await useApi().$api(path, { headers: { 'X-Liwan-Expected-Company-Id': '9', cookie: 'private' } })
    expect((globalThis as any).$fetch.mock.calls[0][1].headers).toEqual({})
  })

  it('sends nothing before me is known, and nothing to a path that forwards no identity', async () => {
    nuxtMe(null)
    const unknown = useApi()
    await unknown.$api('/api/v1/hr/leave/types')
    expect((globalThis as any).$fetch.mock.calls[0][1].headers).not.toHaveProperty('X-Liwan-Expected-Company-Id')
    nuxtMe(5)
    await useApi().$api('https://elsewhere.example/api/v1/x')
    expect((globalThis as any).$fetch.mock.calls[1][1].headers).toEqual({})
  })

  it('lets a screen that states its own company replace it instead of doubling it', async () => {
    nuxtMe(5)
    await useApi().$api('/api/v1/finance/setup/fiscal', { method: 'PATCH', headers: { 'X-Liwan-Expected-Company-Id': '2' } })
    expect((globalThis as any).$fetch.mock.calls[0][1].headers).toEqual({ 'X-Liwan-Expected-Company-Id': '2' })
  })

  it('states no company on a request that names its target itself', async () => {
    nuxtMe(5)
    await useApi().$api('/api/v1/me/company', { method: 'POST', statesCompany: false })
    expect((globalThis as any).$fetch.mock.calls[0][1].headers).toEqual({})
  })
})
