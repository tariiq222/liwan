import { MeSchema, MobileInputSchema, type Me } from '@liwan/contracts'
import { sessionEndReason, type SessionEndReason } from '../utils/tenantSuspension'

// Pure and Nuxt-import-free so it can be unit tested directly: 401 means "not
// logged in" (redirect to /login), and 403 is a refusal that ended the session (suspension, expired demo);
// any other error is a genuine server failure that must not be silently treated the same way.
export function isLoggedOutError(error: unknown): boolean {
  const statusCode = (error as { statusCode?: number } | null | undefined)?.statusCode
  return statusCode === 401 || statusCode === 403
}

// The HTTP status a failed read was answered with, or undefined when no answer arrived (network failure, timeout).
// Nuxt's useAsyncData wraps rejected errors in an H3Error that defaults statusCode to 500 when the
// input had no HTTP status, keeping the FetchError or its underlying network/timeout Error in `cause`.
// A real HTTP 500 carries status 500 / response on `cause` (and/or statusMessage/data); a no-response
// failure carries none of those, so treat its synthesized 500 as no HTTP status.
type FailedRead = {
  statusCode?: number
  status?: number
  statusMessage?: string
  statusText?: string
  data?: unknown
  cause?: unknown
  response?: { status?: number }
} | null | undefined
export function answeredStatus(error: unknown): number | undefined {
  const statusOf = (failed: FailedRead) => {
    const status = failed?.statusCode ?? failed?.status ?? failed?.response?.status
    return typeof status === 'number' ? status : undefined
  }
  const e = error as FailedRead
  const status = statusOf(e)
  if (status === 500 && e?.cause && typeof e.cause === 'object' && e.data === undefined && !e.statusMessage && !e.statusText && statusOf(e.cause as FailedRead) === undefined) return undefined
  return status
}

// Why the API ended this session (a suspended tenant, an expired demo), or null for any other answer: the user is
// logged out and must be told why instead of being shown an empty form.
// Odoo's body carries the code at `data.code`; the Nitro session admission wraps it at `data.data.code`.
export function sessionEndReasonOfError(error: unknown): SessionEndReason | null {
  const e = error as { statusCode?: number; data?: { code?: unknown; data?: { code?: unknown } } } | null | undefined
  return isLoggedOutError(e) ? sessionEndReason(e?.data?.code ?? e?.data?.data?.code) : null
}

// A zod failure thrown inside `transform` reaches us wrapped: our transform rethrows
// it with Nuxt's `createError(...)` (h3's, auto-imported), which produces an H3Error (statusCode: 502) that
// preserves the original as `.cause`. Deliberate h3 errors survive Nuxt's SSR error
// masking, while a bare ZodError would be replaced by a generic 500 with no `cause`.
// So a schema error is never a bare ZodError in practice - it's an H3Error wrapper
// around one. Detect both the wrapped and bare shapes without gating on statusCode,
// since the wrapper's statusCode (502) does not distinguish it from other server errors.
export function isSchemaError(error: unknown): boolean {
  if (!error || typeof error !== 'object') return false
  const e = error as { name?: string; cause?: unknown; data?: { name?: string } }
  if (e.name === 'ZodError') return true
  if (e.cause && typeof e.cause === 'object' && (e.cause as { name?: string }).name === 'ZodError') return true
  if (e.data?.name === 'ZodError') return true
  return false
}

export function useMe(options: { immediate?: boolean } = {}) {
  // Capture in the synchronous Nuxt scope: computed policy consumers also run after that scope has ended.
  const commercialFlag: unknown = useRuntimeConfig().public.customerCommercialEnabled
  const customerCommercialEnabled = commercialFlag === true || commercialFlag === 'true'
  const headers = useRequestHeaders(['cookie'])
  // Nuxt's default SSR initial cache reads static data, so later consumers can
  // fetch again after middleware resolved this request's identity. Reuse that
  // identity while rendering and while hydrating: Nuxt turns `immediate` into a
  // server-prefetch boundary on both sides, and Vue derives `useId` from those
  // boundaries, so the server and the hydrating client must decide it the same
  // way. Later client refresh/cancellation stays unchanged.
  const initialMe = import.meta.server || useNuxtApp().isHydrating ? useNuxtData<Me | null>('me').data.value : undefined
  const request = useFetch<Me | null>('/api/v1/me', {
    key: 'me',
    headers,
    immediate: options.immediate !== false && initialMe === undefined,
    retry: 0,
    dedupe: import.meta.server ? 'defer' : 'cancel',
    // 401 = not logged in: the request still errors, and `me` resolves to null below.
    transform: (raw) => {
      try {
        return raw ? MeSchema.parse(raw) : null
      } catch (error) {
        throw createError({ statusCode: 502, statusMessage: 'invalid_response', cause: error })
      }
    },
  })
  const { data, refresh, error } = request
  const sections = useTenantSections()
  // Add UI-only context to the identity, leaving the fetched /me payload and non-commercial references unchanged.
  const me = computed(() => {
    if (error.value || !data.value) return null
    const hasSections = Object.keys(sections.value).length > 0
    if (!hasSections && !customerCommercialEnabled) return data.value
    return { ...data.value, ...(hasSections ? { sections: sections.value } : {}), ...(customerCommercialEnabled ? { customerCommercialEnabled } : {}) }
  })
  // Ownership is cache/view provenance only, never a source of authorization.
  // Nuxt settles data/error before status, so pending and unverified failures
  // must not look like a confirmed anonymous session to lifecycle consumers.
  const ownershipIdentity = computed(() => {
    if (request.status.value === 'success') return me.value
    if (request.status.value === 'error' && isLoggedOutError(error.value)) return null
    return undefined
  })
  const loggedIn = computed(() => me.value !== null)
  return { me, ownershipIdentity, customerCommercialEnabled, refresh, loggedIn, error, ready: request }
}

/** Where a signed-in user who has no mobile number yet is sent, and the only page besides sign-out that answers meanwhile. */
export const MOBILE_STEP_PATH = '/account/mobile'

/**
 * The route to send `me` to instead of `to`: the mobile step while the server says a number is required. A public page
 * needs no identity, and the step itself is where the user is going.
 */
export function mobileStepRedirect(
  me: Pick<Me, 'mobile_required'> | null,
  to: { path: string; fullPath: string; meta?: { access?: string } },
): { path: string; query?: { next: string } } | null {
  if (!me?.mobile_required || to.meta?.access === 'public' || to.path === MOBILE_STEP_PATH) return null
  return to.fullPath === '/' ? { path: MOBILE_STEP_PATH } : { path: MOBILE_STEP_PATH, query: { next: to.fullPath } }
}

/** Arabic-Indic (٠-٩) and Persian (۰-۹) digits as ASCII digits: keyboards in Arabic locales type them. */
function toAsciiDigits(value: string): string {
  return value
    .replace(/[٠-٩]/g, digit => String(digit.charCodeAt(0) - 0x0660))
    .replace(/[۰-۹]/g, digit => String(digit.charCodeAt(0) - 0x06F0))
}

/**
 * What a person typed as E.164: the default country is +966, so a local number (05xxxxxxxx or 5xxxxxxxx) gets it,
 * and the trunk 0 people keep after the country code (+966 05…) is dropped.
 * Anything else is returned cleaned but otherwise as typed, for the contract to accept or refuse.
 */
export function normalizeMobileInput(raw: string): string {
  const typed = toAsciiDigits(raw).replace(/[\s\-().]/g, '')
  const international = (() => {
    if (typed.startsWith('+')) return typed
    if (typed.startsWith('00')) return `+${typed.slice(2)}`
    if (typed.startsWith('966')) return `+${typed}`
    if (typed.startsWith('0')) return `+966${typed.slice(1)}`
    return /^5\d{8}$/.test(typed) ? `+966${typed}` : typed
  })()
  return international.replace(/^\+9660/, '+966')
}

/** Asks the server to send a verification code to the signed-in user's own mobile, saving the number unverified.
 * The save clears the verified stamp of the number it replaces, so `me` is read again rather than kept. */
export function useRequestMobileCode() {
  const { $api } = useApi()
  return async (mobile: string): Promise<Me> => {
    const body = MobileInputSchema.parse({ mobile })
    const saved = await $api('/api/v1/me/mobile/code', { method: 'POST', body, schema: MeSchema })
    await refreshNuxtData('me')
    return saved
  }
}

/** Consumes the code the server sent and stamps the number verified; the account can then sign in by SMS. */
export function useVerifyMobileCode() {
  const { $api } = useApi()
  return async (code: string): Promise<Me> => {
    const saved = await $api('/api/v1/me/mobile/verify', { method: 'POST', body: { code }, schema: MeSchema })
    await refreshNuxtData('me')
    return saved
  }
}
