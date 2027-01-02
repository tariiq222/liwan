import { computed, onBeforeUnmount, ref, shallowRef, toValue, watch, type MaybeRefOrGetter } from 'vue'
import {
  BuyLinkChallengeRequestSchema, BuyLinkChallengeSchema, BuyLinkOrderSchema, BuyLinkPreviewSchema,
  BuyLinkQuoteSchema, BuyLinkTokenSchema, BuyLinkVerifiedSchema, BuyLinkVerifyRequestSchema,
  type BuyLinkPreview, type BuyLinkQuote,
} from '@liwan/contracts'
import type { ZodType } from 'zod'
import { normalizeDigits } from '../utils/moneyInput'
import { useApi } from './useApi'

/** Arabic/Persian keyboards and pasted bidi marks produce the same ASCII code sent to the server. */
export const normalizeBuyCode = (code: string) => normalizeDigits(code).replace(/[\s\u200e\u200f\u061c\u2066-\u2069]/g, '')

/** The reason of a live link that sells nothing now. The server never tells the buyer why, and no detail of theirs would change it. */
const LINK_UNAVAILABLE = 'buy_link_unavailable'

/** The bearer, proof and quote live only in this mounted view. No SSR payload, browser storage or query cache. */
export function createBuyLinkFlow(token: MaybeRefOrGetter<unknown>, api: ReturnType<typeof useApi>['$api']) {
  const preview = shallowRef<BuyLinkPreview | null>(null)
  const quote = shallowRef<BuyLinkQuote | null>(null)
  const error = shallowRef<unknown>(null)
  const quantity = ref(1)
  const challengeId = ref<string | null>(null)
  const resendAt = ref(0)
  const verified = ref(false)
  const busy = ref(false)
  const loading = ref(false)
  const priceChanged = ref(false)
  let buyerToken: string | null = null
  let generation = 0
  let controller = new AbortController()
  const accessToken = () => BuyLinkTokenSchema.safeParse({ access_token: toValue(token) })
  const validQuantity = computed(() => !!preview.value && Number.isSafeInteger(quantity.value) && quantity.value >= preview.value.min_quantity && quantity.value <= preview.value.max_quantity)
  const unavailable = computed(() => {
    const failure = error.value as { status?: number; details?: { reason?: unknown } } | null
    // The first read sends nothing the buyer entered, so any 422 of it is about the link.
    return failure?.status === 422 && (!preview.value || failure.details?.reason === LINK_UNAVAILABLE)
  })
  watch(quantity, () => { quote.value = null; priceChanged.value = false }, { flush: 'sync' })

  function resetBuyer() {
    generation++
    controller.abort()
    controller = new AbortController()
    buyerToken = null
    challengeId.value = null
    verified.value = false
    quote.value = null
    resendAt.value = 0
    error.value = null
    priceChanged.value = false
    busy.value = false
    loading.value = false
  }
  function cancel() { resetBuyer(); preview.value = null }
  watch(() => toValue(token), cancel, { flush: 'sync' })
  const isCurrent = (owner: number) => owner === generation && !controller.signal.aborted
  function post<T>(action: string, body: unknown, schema: ZodType<T>) {
    return api(`/api/v1/public/payments/buy-links/${action}`, { method: 'POST', body, schema, signal: controller.signal, statesCompany: false })
  }
  async function load() {
    cancel()
    const parsed = accessToken()
    if (!parsed.success) return
    const owner = generation
    loading.value = true
    try {
      const result = await post('preview', parsed.data, BuyLinkPreviewSchema)
      if (!isCurrent(owner)) return
      preview.value = result
      quantity.value = result.min_quantity
    } catch (failure) { if (isCurrent(owner)) error.value = failure }
    finally { if (isCurrent(owner)) loading.value = false }
  }
  async function act(run: (owner: number) => Promise<void>) {
    if (busy.value || !preview.value) return
    const owner = generation
    error.value = null
    busy.value = true
    try { await run(owner) }
    catch (failure) { if (isCurrent(owner)) error.value = failure }
    finally { if (isCurrent(owner)) busy.value = false }
  }
  async function challenge(email: string) {
    if (Date.now() < resendAt.value) return
    const parsed = BuyLinkChallengeRequestSchema.safeParse({ access_token: toValue(token), email: email.trim() })
    if (!parsed.success) return
    await act(async owner => {
      const result = await post('challenge', parsed.data, BuyLinkChallengeSchema)
      if (isCurrent(owner)) { challengeId.value = result.challenge_id; resendAt.value = Date.now() + result.resend_after * 1000 }
    })
  }
  async function verify(code: string) {
    const parsed = BuyLinkVerifyRequestSchema.safeParse({ access_token: toValue(token), challenge_id: challengeId.value, code: normalizeBuyCode(code) })
    if (!parsed.success) return
    await act(async owner => {
      const result = await post('verify', parsed.data, BuyLinkVerifiedSchema)
      if (isCurrent(owner)) { buyerToken = result.buyer_token; verified.value = true; challengeId.value = null }
    })
  }
  async function readQuote(owner: number) {
    const result = await post('quote', { access_token: toValue(token), buyer_token: buyerToken, quantity: quantity.value }, BuyLinkQuoteSchema)
    if (!isCurrent(owner)) return
    // A malformed server quote can never confirm a different quantity.
    if (result.quantity !== quantity.value) throw new Error('Invalid quote quantity')
    quote.value = result
  }
  async function requestQuote() {
    if (!verified.value || !validQuantity.value) return
    quote.value = null
    priceChanged.value = false
    await act(readQuote)
  }
  async function confirm(): Promise<string | null> {
    const reviewed = quote.value
    if (busy.value || !verified.value || !validQuantity.value || !reviewed || reviewed.quantity !== quantity.value) return null
    let path: string | null = null
    await act(async owner => {
      try {
        const result = await post('order', { access_token: toValue(token), buyer_token: buyerToken, quote_token: reviewed.quote_token, quantity: reviewed.quantity }, BuyLinkOrderSchema)
        if (isCurrent(owner)) path = result.path
      } catch (failure) {
        if (!isCurrent(owner)) return
        const conflict = failure as { status?: number; details?: { reason?: unknown } }
        if (conflict.status !== 409 || conflict.details?.reason !== 'price_changed') throw failure
        quote.value = null
        priceChanged.value = true
        await readQuote(owner)
      }
    })
    return path
  }
  return { preview, quote, error, unavailable, quantity, challengeId, resendAt, verified, busy, loading, priceChanged, validQuantity, load, challenge, verify, requestQuote, confirm, cancel, resetBuyer }
}

export function useBuyLink(token: MaybeRefOrGetter<unknown>) {
  const { $api } = useApi()
  const flow = createBuyLinkFlow(token, $api)
  onBeforeUnmount(flow.cancel)
  return flow
}
