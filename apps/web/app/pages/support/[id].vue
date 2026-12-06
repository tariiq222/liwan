<script setup lang="ts">
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { HelpdeskPortalTicketSchema } from '@liwan/contracts'
import { useLocaleChoice } from '@/composables/useLocaleChoice'

// The page an invited customer opens from their ticket link: no account, no session. The token in the address is the
// only credential. They read the thread, answer it, or close the ticket. Only a missing/malformed link or a 400/403/404
// answer marks the link invalid; transient network, 5xx or 429 failures offer a retry instead.
definePageMeta({ layout: false, access: 'public' })

const REPLY_MAX_LENGTH = 5000
const REPLY_HINT_THRESHOLD = 4000

const route = useRoute()
const { t } = useI18n()
const { $api } = useApi()
const queryClient = useQueryClient()
const hydrated = useHydrated()
const { other, choose } = useLocaleChoice()
const { branding } = useBranding()

const ticketId = computed(() => Number(route.params.id))
const token = computed(() => (typeof route.query.token === 'string' ? route.query.token.trim() : ''))
const hasValidLinkShape = computed(() => Number.isSafeInteger(ticketId.value) && ticketId.value > 0 && Boolean(token.value) && token.value.length <= 128)
const path = computed(() => `/api/v1/public/helpdesk/tickets/${ticketId.value}`)
const queryKey = computed(() => ['helpdesk', 'portal', ticketId.value, token.value] as const)

const page = useQuery({
  queryKey,
  enabled: hasValidLinkShape,
  retry: false,
  queryFn: () => $api(path.value, { query: { token: token.value }, schema: HelpdeskPortalTicketSchema }),
})

const data = computed(() => page.data.value ?? null)
const companyName = computed(() => data.value?.company.name ?? branding.value?.name ?? t('helpdesk.portal.title'))
const hasContact = computed(() => Boolean(data.value?.company.phone || data.value?.company.email))

useHead(() => ({
  title: data.value
    ? `${t('helpdesk.portal.ticketTitle', { number: data.value.number })} — ${companyName.value}`
    : `${t('helpdesk.portal.title')} — ${companyName.value}`,
}))

function errorStatus(cause: unknown): number | null {
  return typeof cause === 'object' && cause !== null && 'status' in cause && typeof cause.status === 'number' ? cause.status : null
}

// A missing/malformed link or 400/403/404 means the link is unusable; 5xx, 429 and network failures offer retry.
const invalidLink = computed(() => {
  if (!hasValidLinkShape.value) return true
  if (!page.isError.value) return false
  const status = errorStatus(page.error.value)
  return status === 404 || status === 403 || status === 400
})
const unavailable = computed(() => page.isError.value && !invalidLink.value)

const body = ref('')
const failure = ref<string | null>(null)
const confirming = ref(false)
const replyLimitHint = computed(() => (body.value.length >= REPLY_HINT_THRESHOLD ? `${body.value.length} / ${REPLY_MAX_LENGTH}` : undefined))

watch([ticketId, token], () => {
  body.value = ''
  failure.value = null
  confirming.value = false
})

type ReplyVariables = { ticketId: number; token: string; body: string }
type CloseVariables = { ticketId: number; token: string }

const reply = useMutation({
  mutationFn: (vars: ReplyVariables) => $api(`/api/v1/public/helpdesk/tickets/${vars.ticketId}/messages`, {
    method: 'POST', query: { token: vars.token }, body: { body: vars.body }, schema: HelpdeskPortalTicketSchema,
  }),
  onSuccess: (saved, vars) => {
    queryClient.setQueryData(['helpdesk', 'portal', vars.ticketId, vars.token], saved)
    if (ticketId.value === vars.ticketId && token.value === vars.token) body.value = ''
  },
})

const close = useMutation({
  mutationFn: (vars: CloseVariables) => $api(`/api/v1/public/helpdesk/tickets/${vars.ticketId}/close`, {
    method: 'POST', query: { token: vars.token }, body: {}, schema: HelpdeskPortalTicketSchema,
  }),
  onSuccess: (saved, vars) => {
    queryClient.setQueryData(['helpdesk', 'portal', vars.ticketId, vars.token], saved)
    if (ticketId.value === vars.ticketId && token.value === vars.token) confirming.value = false
  },
})

const busy = computed(() => reply.isPending.value || close.isPending.value)

async function send() {
  const text = body.value.trim()
  if (!text || !hydrated.value || busy.value) return
  const targetId = ticketId.value
  const targetToken = token.value
  failure.value = null
  try {
    await reply.mutateAsync({ ticketId: targetId, token: targetToken, body: text })
  } catch {
    // A customer without an account never sees an internal refusal («your session expired», «the subscription is
    // read-only»): those belong to the tenant, so the portal answers with one neutral line whatever came back.
    if (ticketId.value === targetId && token.value === targetToken) failure.value = t('helpdesk.portal.failed')
  }
}

async function closeTicket() {
  if (!hydrated.value || busy.value) return
  const targetId = ticketId.value
  const targetToken = token.value
  failure.value = null
  try {
    await close.mutateAsync({ ticketId: targetId, token: targetToken })
  } catch {
    if (ticketId.value === targetId && token.value === targetToken) failure.value = t('helpdesk.portal.failed')
  }
}
</script>

<template>
  <main data-app="helpdesk" data-testid="helpdesk-portal" class="min-h-svh bg-(--liwan-canvas) p-4 md:p-10">
    <SharedStandalonePage variant="print">
      <header class="grid gap-2">
        <div class="liwan-print-hide flex justify-end">
          <UButton
            type="button"
            size="sm"
            color="neutral"
            variant="ghost"
            icon="i-lucide-languages"
            :disabled="!hydrated"
            :label="other.name"
            :aria-label="t('nav.language')"
            data-testid="portal-locale-switch"
            @click="choose(other.code)"
          />
        </div>
        <div class="flex flex-col items-center text-center">
          <div v-if="branding?.logo_url" class="mb-3 inline-flex items-center justify-center rounded-inner bg-white p-1.5">
            <img :src="branding.logo_url" :alt="companyName" class="h-12 w-auto max-w-full object-contain" />
          </div>
          <span v-else class="mb-3 inline-flex size-10 items-center justify-center rounded-tile liwan-app-tile" aria-hidden="true">
            <UIcon name="i-lucide-life-buoy" class="size-5" />
          </span>
          <p class="text-sm text-muted" data-testid="helpdesk-portal-company">{{ companyName }}</p>
          <h1 class="mt-1 font-display text-xl font-bold text-highlighted" data-testid="helpdesk-portal-title">
            <template v-if="data"><bdi dir="ltr" class="tabular-nums">{{ data.number }}</bdi> · {{ data.subject }}</template>
            <template v-else>{{ t('helpdesk.portal.title') }}</template>
          </h1>
          <div v-if="data" class="mt-2 flex flex-wrap items-center justify-center gap-2">
            <SharedStatusBadge :tone="data.stage.closed ? 'neutral' : 'info'" :label="data.stage.name" size="sm" data-testid="helpdesk-portal-stage" />
            <span class="text-xs text-muted" data-testid="helpdesk-portal-created">
              {{ t('helpdesk.portal.createdAt', { at: formatDateTime(data.created_at, 'Asia/Riyadh') }) }}
            </span>
          </div>
          <p v-else class="mt-1 text-sm text-muted">{{ t('helpdesk.portal.subtitle') }}</p>
        </div>
      </header>

      <UAlert
        v-if="invalidLink"
        role="alert"
        color="error"
        variant="subtle"
        icon="i-lucide-link-2-off"
        :title="t('helpdesk.portal.invalidTitle')"
        :description="t('helpdesk.portal.invalid')"
        data-testid="helpdesk-portal-invalid"
      />

      <div v-else-if="unavailable" class="grid gap-(--liwan-gap-card)">
        <UAlert
          role="alert"
          color="warning"
          variant="subtle"
          icon="i-lucide-cloud-off"
          :title="t('helpdesk.portal.unavailableTitle')"
          :description="t('helpdesk.portal.unavailable')"
          data-testid="helpdesk-portal-unavailable"
        />
        <UButton
          type="button"
          color="neutral"
          variant="outline"
          size="lg"
          class="w-full justify-center sm:w-auto sm:justify-self-start"
          icon="i-lucide-refresh-cw"
          :loading="page.isFetching.value"
          :disabled="!hydrated"
          :label="t('helpdesk.portal.retry')"
          data-testid="helpdesk-portal-retry"
          @click="() => page.refetch()"
        />
      </div>

      <div v-else-if="data" class="grid gap-(--liwan-gap-card)">
        <UAlert
          v-if="data.stage.closed"
          role="status"
          color="neutral"
          variant="subtle"
          icon="i-lucide-circle-check"
          :title="t('helpdesk.portal.closedTitle')"
          :description="data.closed_at ? t('helpdesk.portal.closedAt', { at: formatDateTime(data.closed_at, 'Asia/Riyadh') }) : t('helpdesk.portal.closedBody')"
          data-testid="helpdesk-portal-closed"
        />

        <SharedRecordSection v-if="data.description.trim()" variant="panel" :title="t('helpdesk.portal.request')" data-testid="helpdesk-portal-description">
          <SharedRichText :html="data.description" />
        </SharedRecordSection>

        <SharedRecordSection variant="panel" :title="t('helpdesk.portal.conversation')" data-testid="helpdesk-portal-thread">
          <template #actions>
            <UButton
              type="button"
              color="neutral"
              variant="outline"
              size="sm"
              icon="i-lucide-refresh-cw"
              class="liwan-print-hide"
              :loading="page.isFetching.value"
              :disabled="!hydrated"
              :label="t('helpdesk.portal.refresh')"
              data-testid="helpdesk-portal-refresh"
              @click="() => page.refetch()"
            />
          </template>
          <SharedEmptyState v-if="!data.messages.length" :title="t('helpdesk.portal.noReplies')" />
          <ul v-else class="grid gap-(--liwan-gap-card)">
            <SharedSubCard
              v-for="message in data.messages"
              :key="message.id"
              as="li"
              :tone="message.from_customer ? 'tinted' : 'default'"
              class="grid gap-2"
              :data-testid="`helpdesk-portal-message-${message.id}`"
            >
              <div class="flex flex-wrap items-center justify-between gap-2">
                <div class="flex flex-wrap items-center gap-2">
                  <SharedStatusBadge
                    size="sm"
                    :tone="message.from_customer ? 'neutral' : 'info'"
                    :label="t(message.from_customer ? 'helpdesk.portal.you' : 'helpdesk.portal.supportTeam')"
                  />
                  <span v-if="message.author.trim()" class="text-sm font-medium text-highlighted" data-testid="helpdesk-portal-author">{{ message.author.trim() }}</span>
                </div>
                <bdi dir="ltr" class="text-xs text-muted tabular-nums">{{ formatDateTime(message.created_at, 'Asia/Riyadh') }}</bdi>
              </div>
              <SharedRichText :html="message.body" size="sm" />
            </SharedSubCard>
          </ul>

          <div v-if="data.actions.reply" class="liwan-print-hide mt-4 grid gap-(--liwan-gap-card)">
            <UFormField :label="t('helpdesk.portal.replyLabel')" :hint="replyLimitHint">
              <UTextarea
                v-model="body"
                class="w-full"
                :rows="3"
                :maxlength="REPLY_MAX_LENGTH"
                :disabled="!hydrated || busy"
                :placeholder="t('helpdesk.portal.placeholder')"
                data-testid="helpdesk-portal-reply"
              />
            </UFormField>
            <div class="flex justify-end">
              <UButton
                type="button"
                size="lg"
                icon="i-lucide-send"
                :loading="reply.isPending.value"
                :disabled="!hydrated || busy || !body.trim()"
                :label="t('helpdesk.portal.send')"
                data-testid="helpdesk-portal-send"
                @click="send"
              />
            </div>
          </div>
        </SharedRecordSection>

        <UAlert
          v-if="failure"
          role="alert"
          color="error"
          variant="subtle"
          icon="i-lucide-circle-alert"
          :title="failure"
          data-testid="helpdesk-portal-error"
        />

        <div v-if="data.actions.close" class="liwan-print-hide">
          <SharedInlineConfirm
            v-if="confirming"
            :title="t('helpdesk.portal.closeConfirm')"
            :confirm-label="t('helpdesk.portal.close')"
            :cancel-label="t('app.cancel')"
            :pending="close.isPending.value"
            color="primary"
            @confirm="closeTicket"
            @cancel="confirming = false"
          />
          <UButton
            v-else
            type="button"
            color="neutral"
            variant="outline"
            size="lg"
            icon="i-lucide-check"
            :disabled="!hydrated || busy"
            :label="t('helpdesk.portal.close')"
            data-testid="helpdesk-portal-close"
            @click="confirming = true"
          />
        </div>

        <SharedSubCard v-if="hasContact" tone="tinted" class="grid gap-2 text-sm" data-testid="helpdesk-portal-contact">
          <p class="font-medium text-highlighted">{{ t('helpdesk.portal.contactTitle') }}</p>
          <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
            <a v-if="data.company.phone" :href="`tel:${data.company.phone}`" class="inline-flex items-center gap-1.5 text-primary hover:underline" data-testid="helpdesk-portal-phone">
              <UIcon name="i-lucide-phone" class="size-4 shrink-0" aria-hidden="true" />
              <bdi dir="ltr" class="tabular-nums">{{ data.company.phone }}</bdi>
            </a>
            <a v-if="data.company.email" :href="`mailto:${data.company.email}`" class="inline-flex items-center gap-1.5 text-primary hover:underline" data-testid="helpdesk-portal-email">
              <UIcon name="i-lucide-mail" class="size-4 shrink-0" aria-hidden="true" />
              <bdi dir="ltr">{{ data.company.email }}</bdi>
            </a>
          </div>
        </SharedSubCard>
      </div>

      <!-- Between a finished query and its data (query-core's `isPending && !isFetching` window) every branch above is
           false, so keep the loading state rather than an empty page. -->
      <SharedLoadingSkeleton v-else />
    </SharedStandalonePage>
  </main>
</template>
