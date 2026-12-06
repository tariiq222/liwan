<script setup lang="ts">
import type { SalesPublicQuotation, SalesSignatureMethod } from '@liwan/contracts'
import SalesQuoteAnswer from '@/components/sales/SalesQuoteAnswer.vue'
import SalesQuoteDocument from '@/components/sales/SalesQuoteDocument.vue'
import SalesQuoteHeader from '@/components/sales/SalesQuoteHeader.vue'
import SalesQuotePayment from '@/components/sales/SalesQuotePayment.vue'
import SalesQuoteStatus from '@/components/sales/SalesQuoteStatus.vue'
import { isInvalidQuoteLink, quoteAnswerErrorKey, quoteChanged, quoteNeedsSignature, quotePaymentShown, quotePdfHref, quoteView } from '@/composables/sales/salesQuote'
import { useSalesQuotation, useSalesQuotationAnswer } from '@/composables/sales/useSalesQuotation'

// The public page a customer opens from the link of a quotation they were sent: no account, no session. The access token
// in the address is the only credential. They read the quotation, download it as a PDF or print it, and, when the sender
// allows it, accept it (with a signature when asked) or decline it, and pay it when the sender asked for payment to confirm it.
definePageMeta({ layout: false, access: 'public' })

const { t } = useI18n()
const hydrated = useHydrated()
const { link, data: quote, error, isError, isFetching, refetch } = useSalesQuotation()
const answers = useSalesQuotationAnswer()

const invalidLink = computed(() => !link.value || isInvalidQuoteLink(error.value))
const open = computed(() => quote.value !== undefined && quoteView(quote.value) === 'open')
const payment = computed(() => (quote.value ? quotePaymentShown(quote.value) : null))
const signed = computed(() => quote.value?.answer === 'accepted' && Boolean(quote.value.signed_by))
const hasContact = computed(() => Boolean(quote.value?.company_contact.phone || quote.value?.company_contact.email))
const pending = computed(() => {
  if (answers.accept.isPending.value) return 'accept'
  return answers.decline.isPending.value ? 'decline' : null
})
const actionError = ref<string | null>(null)
const downloadingPdf = ref(false)
const pdfError = ref<string | null>(null)

function scrollToPayment() {
  if (typeof document === 'undefined') return
  const target = document.getElementById('quote-payment')
  if (!target) return
  const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  target.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'center' })
}

async function downloadPdf() {
  if (!link.value || !hydrated.value || downloadingPdf.value) return
  downloadingPdf.value = true
  pdfError.value = null
  try {
    const response = await fetch(quotePdfHref(link.value), { credentials: 'omit' })
    const contentType = (response.headers.get('content-type') ?? '').toLowerCase()
    if (!response.ok || !contentType.includes('application/pdf')) {
      pdfError.value = t(response.status === 429 ? 'sales.quote.errors.rateLimited' : 'sales.quote.pdfError')
      return
    }
    const blob = await response.blob()
    const blobUrl = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = blobUrl
    const stem = (quote.value?.number ?? '').replace(/[^\w-]+/g, '-').replace(/^-+|-+$/g, '') || 'quotation'
    anchor.download = `${stem}.pdf`
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    setTimeout(() => URL.revokeObjectURL(blobUrl), 1000)
  } catch {
    pdfError.value = t('sales.quote.pdfError')
  } finally {
    downloadingPdf.value = false
  }
}

function printQuote() {
  if (typeof window !== 'undefined') window.print()
}

async function answer(call: () => Promise<SalesPublicQuotation>, after?: (updated: SalesPublicQuotation) => Promise<void> | void) {
  if (!link.value || pending.value) return
  actionError.value = null
  try {
    const updated = await call()
    await after?.(updated)
  } catch (cause) {
    actionError.value = t(quoteAnswerErrorKey(cause))
    // The quotation may have been answered, confirmed or expired meanwhile: read it again so the page tells the truth.
    if (quoteChanged(cause)) await refetch()
  }
}

const accept = (body: { signedBy?: string; signature?: string; signatureMethod?: SalesSignatureMethod }) => answer(
  () => answers.accept.mutateAsync({ link: link.value!, ...body }),
  async updated => {
    if (updated.payment?.state === 'payable') {
      await nextTick()
      scrollToPayment()
    }
  },
)
const decline = (reason: string | undefined) => answer(() => answers.decline.mutateAsync({ link: link.value!, reason }))
</script>

<template>
  <main class="min-h-svh bg-(--liwan-canvas) p-4 md:p-10">
    <SharedStandalonePage variant="print">
      <SalesQuoteHeader :title="quote ? t('sales.quote.title', { number: quote.number }) : t('sales.quote.heading')" :company="quote?.company_name ?? null" />
      <UAlert v-if="invalidLink" role="alert" color="error" variant="subtle" icon="i-lucide-link-2-off" :title="t('sales.quote.states.invalidLink.title')" :description="t('sales.quote.states.invalidLink.body')" data-testid="quote-invalid" />
      <div v-else-if="quote && link" class="grid gap-(--liwan-gap-card)">
        <SalesQuoteStatus v-if="!open" :quote="quote" @go-to-payment="scrollToPayment" />
        <SalesQuoteDocument :quote="quote" />
        <div class="liwan-print-hide grid gap-2">
          <div class="flex flex-wrap justify-end gap-2">
            <UButton
              type="button"
              color="neutral"
              variant="outline" size="lg"
              icon="i-lucide-printer"
              :disabled="!hydrated"
              :label="t('sales.quote.print')"
              data-testid="quote-print"
              @click="printQuote"
            />
            <UButton
              type="button"
              color="neutral"
              variant="outline" size="lg"
              icon="i-lucide-download"
              :loading="downloadingPdf"
              :disabled="!hydrated || downloadingPdf"
              :label="t(signed ? 'sales.quote.pdfSigned' : 'sales.quote.pdf')"
              data-testid="quote-pdf"
              @click="downloadPdf"
            />
          </div>
          <UAlert v-if="pdfError" role="alert" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="pdfError" data-testid="quote-pdf-error" />
        </div>
        <SalesQuoteAnswer v-if="open && (quote.can_accept || quote.can_decline)" class="liwan-print-hide" :quote="quote" :pending="pending" :error="actionError" @accept="accept" @decline="decline" />
        <SalesQuotePayment class="liwan-print-hide" :payment="payment" :refreshing="isFetching" :sign-first="quoteNeedsSignature(quote)" :accept-first="open && quote.can_accept" @refresh="() => refetch()" />
        <SharedSubCard v-if="hasContact" tone="tinted" class="grid gap-2 text-sm" data-testid="quote-company-contact">
          <p class="font-medium text-highlighted">{{ t('sales.quote.contactTitle') }}</p>
          <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
            <a v-if="quote.company_contact.phone" :href="`tel:${quote.company_contact.phone}`" class="inline-flex items-center gap-1.5 text-primary hover:underline" data-testid="quote-company-phone">
              <UIcon name="i-lucide-phone" class="size-4 shrink-0" aria-hidden="true" />
              <bdi dir="ltr" class="tabular-nums">{{ quote.company_contact.phone }}</bdi>
            </a>
            <a v-if="quote.company_contact.email" :href="`mailto:${quote.company_contact.email}`" class="inline-flex items-center gap-1.5 text-primary hover:underline" data-testid="quote-company-email">
              <UIcon name="i-lucide-mail" class="size-4 shrink-0" aria-hidden="true" />
              <bdi dir="ltr">{{ quote.company_contact.email }}</bdi>
            </a>
          </div>
        </SharedSubCard>
      </div>
      <div v-else-if="isError" class="grid gap-(--liwan-gap-card)">
        <UAlert role="alert" color="warning" variant="subtle" icon="i-lucide-cloud-off" :title="t('sales.quote.states.unavailable.title')" :description="t('sales.quote.states.unavailable.body')" data-testid="quote-unavailable" />
        <UButton type="button" color="neutral" variant="outline" size="lg" class="w-full justify-center sm:w-auto sm:justify-self-start" icon="i-lucide-refresh-cw" :loading="isFetching" :disabled="!hydrated" :label="t('sales.quote.retry')" data-testid="quote-retry" @click="() => refetch()" />
      </div>
      <SharedLoadingSkeleton v-else />
    </SharedStandalonePage>
  </main>
</template>
