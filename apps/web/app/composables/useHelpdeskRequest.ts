import { computed } from 'vue'
import { useMutation, useQuery } from '@tanstack/vue-query'
import { HelpdeskRequestAnswerSchema, type RequestTypeCode } from '@liwan/contracts'

// A signed-in user's request to the product team (feedback, an issue and, later, a trial or a plan change). The server
// route `/api/feedback` opens the ticket with the product's own integration key, so the browser never names a tenant or
// a user: the body below has no identity field, and the server derives both from the session.
export type HelpdeskRequestInput = {
  type: RequestTypeCode
  subject: string
  body: string
  application?: string
  /** The page the request is about; the page the user came from when left out (the current route if there is none). Only
   * its path is sent. */
  page?: string
}

export const helpdeskRequestKeys = { config: ['helpdesk-request', 'config'] as const }

export type HelpdeskRequestErrorKey = `helpdeskRequest.errors.${'rateLimited' | 'emailRequired' | 'forbidden' | 'invalid' | 'unavailable'}`

/** One text for every failure the user cannot act on (an unreachable desk, a missing route, anything unknown). */
export function helpdeskRequestErrorKey(error: unknown): HelpdeskRequestErrorKey {
  const { code, status } = (error ?? {}) as { code?: unknown; status?: unknown }
  if (code === 'rate_limited' || status === 429) return 'helpdeskRequest.errors.rateLimited'
  if (code === 'email_required') return 'helpdeskRequest.errors.emailRequired'
  if (status === 403) return 'helpdeskRequest.errors.forbidden'
  if (code === 'invalid' || status === 422) return 'helpdeskRequest.errors.invalid'
  return 'helpdeskRequest.errors.unavailable'
}

const MAX_PAGE_LENGTH = 2048

/** The path the desk accepts, without query or fragment: starts with a single '/', at most 2048 characters, else '/'. */
function pageOrRoot(page: string) {
  const path = page.split(/[?#]/, 1)[0]!
  return path.startsWith('/') && !path.startsWith('//') ? path.slice(0, MAX_PAGE_LENGTH) : '/'
}

export function useHelpdeskRequest() {
  const { $api } = useApi()
  const route = useRoute()
  const router = useRouter()
  const hydrated = useHydrated()
  const { t } = useI18n()

  // Whether the product has a desk to send to. False while loading and on any failure, so nothing is offered early.
  const config = useQuery({
    queryKey: helpdeskRequestKeys.config,
    enabled: hydrated,
    queryFn: ({ signal }) => $api<{ configured: boolean }>('/api/feedback/config', { signal }),
    retry: false,
    staleTime: 5 * 60_000,
  })
  const configured = computed(() => config.data.value?.configured === true)
  const configLoading = computed(() => !hydrated.value || config.isLoading.value)

  const mutation = useMutation({
    mutationFn: (body: Record<string, string>) => $api('/api/feedback', { method: 'POST', body, schema: HelpdeskRequestAnswerSchema }),
  })
  const errorKey = computed(() => (mutation.error.value ? helpdeskRequestErrorKey(mutation.error.value) : null))
  const errorMessage = computed(() => (errorKey.value ? t(errorKey.value) : null))

  // The page before the feedback page, from the router's history state; the current route when there is none.
  function previousPage() {
    const back = (router.options.history.state as { back?: unknown } | undefined)?.back
    return typeof back === 'string' && back.startsWith('/') ? back : route.fullPath
  }

  /** Sends exactly the five fields. Resolves with the answer, or with undefined once `errorKey` names the failure. */
  async function submit(input: HelpdeskRequestInput) {
    const { type, subject, body, application, page } = input
    try {
      return await mutation.mutateAsync({ type, subject, body, ...(application ? { application } : {}), page: pageOrRoot(page ?? previousPage()) })
    } catch {
      return undefined
    }
  }

  return {
    configured,
    configLoading,
    submit,
    pending: computed(() => mutation.isPending.value),
    answer: computed(() => mutation.data.value ?? null),
    errorKey,
    errorMessage,
    reset: () => mutation.reset(),
  }
}
