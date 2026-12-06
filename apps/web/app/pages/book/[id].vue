<script setup lang="ts">
import BookHeader from '@/components/appointments/BookHeader.vue'
import BookSlotPicker from '@/components/appointments/BookSlotPicker.vue'
import {
  bookingViewerTimeZone,
  buildBookingIcs,
  canChange,
  formatBookingTimeZone,
  formatMomentRange,
  isBusyRefusal,
  isInvalidBookingLink,
  refusalStatus,
  safeExternalUrl,
} from '@/composables/appointmentBook'
import { useGuestActions, useGuestBooking } from '@/composables/useAppointmentBooking'

// The public page an invited requester opens from the booking link: no account, no session. The access token in the address
// is the only credential. They see the booking, pick a time to schedule or reschedule it, confirm it when the company asks
// them to, download an `.ics` calendar file, and cancel it. A canceled booking's token is gone, so the page keeps the
// answer of the cancel and never reads again.
definePageMeta({ layout: false, access: 'public' })

const { t, locale } = useI18n()
const hydrated = useHydrated()
const { link, data: booking, error, isError, isFetching, refetch } = useGuestBooking()
const actions = useGuestActions()

const invalidLink = computed(() => !link.value || isInvalidBookingLink(error.value))
const busy = computed(() => isBusyRefusal(error.value))
const changeable = computed(() => booking.value !== undefined && canChange(booking.value))
const scheduledRange = computed(() => (booking.value?.start ? formatMomentRange(booking.value.start, booking.value.stop, locale.value) : null))
const activeTimeZone = computed(() => bookingViewerTimeZone(booking.value?.timezone ?? 'Asia/Riyadh'))
const timeZoneLabel = computed(() => formatBookingTimeZone(activeTimeZone.value, locale.value))
const videocallHref = computed(() => safeExternalUrl(booking.value?.videocall_location))
const locationHref = computed(() => safeExternalUrl(booking.value?.location))
const hasContact = computed(() => Boolean(booking.value?.company_contact.phone || booking.value?.company_contact.email))
const canExportCalendar = computed(() => Boolean(booking.value?.start && booking.value?.stop && booking.value.state !== 'canceled'))
const stateTone = { pending: 'warning', scheduled: 'info', confirmed: 'success', canceled: 'destructive' } as const

const rescheduleOpen = ref(false)
const pickerShown = computed(() => !booking.value?.start || rescheduleOpen.value)
const confirmingCancel = ref(false)
// The reason the requester picks when the company requires one; the confirm action waits for it then.
const cancelReason = ref<number>()
const actionError = ref<string | null>(null)
const actionNotice = ref<string | null>(null)
const working = computed(() => actions.schedule.isPending.value || actions.confirm.isPending.value || actions.cancel.isPending.value)
const reasonItems = computed(() => (booking.value?.cancel_reasons ?? []).map(reason => ({ value: reason.id, label: reason.name })))
const needsReason = computed(() => Boolean(booking.value?.cancel_reason_required) && reasonItems.value.length > 0)
const canConfirmCancel = computed(() => !needsReason.value || cancelReason.value !== undefined)

// Why a call was refused, in the requester's words: the time was just taken (409), or the booking no longer allows it (422).
function failureText(cause: unknown): string {
  const status = refusalStatus(cause)
  if (status === 409) return t('appointments.book.errors.taken')
  if (status === 422) return t('appointments.book.errors.notAllowed')
  if (isBusyRefusal(cause)) return t('appointments.book.states.busy.title')
  return t('appointments.book.errors.failed')
}

async function run(call: () => Promise<unknown>, successKey?: string) {
  if (!link.value || working.value) return
  actionError.value = null
  actionNotice.value = null
  try {
    await call()
    confirmingCancel.value = false
    rescheduleOpen.value = false
    if (successKey) actionNotice.value = t(successKey)
  } catch (cause) {
    actionError.value = failureText(cause)
    // The booking may have changed or its link been withdrawn meanwhile: read it again so the page tells the truth.
    if (refusalStatus(cause) === 422 || isInvalidBookingLink(cause)) await refetch()
  }
}

function dismissCancel() {
  confirmingCancel.value = false
  cancelReason.value = undefined
  actionError.value = null
}

function downloadCalendar() {
  if (!booking.value || !hydrated.value) return
  const ics = buildBookingIcs(booking.value)
  if (!ics) return
  const blob = new Blob([ics], { type: 'text/calendar;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  const stem = booking.value.reference?.replace(/[^\w-]+/g, '-') || `appointment-${booking.value.id}`
  anchor.download = `${stem}.ics`
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

const schedule = (start: string) => {
  const wasScheduled = Boolean(booking.value?.start)
  return run(
    () => actions.schedule.mutateAsync({ link: link.value!, start }),
    wasScheduled ? 'appointments.book.feedback.rescheduled' : 'appointments.book.feedback.scheduled',
  )
}
const confirm = () => run(() => actions.confirm.mutateAsync({ link: link.value! }), 'appointments.book.feedback.confirmed')
const cancel = () => run(() => actions.cancel.mutateAsync({ link: link.value!, reasonId: cancelReason.value }))
</script>

<template>
  <SharedStandalonePage>
    <template #header><BookHeader :title="t('appointments.book.title')" :company="booking?.company_name ?? null" :reference="booking?.reference ?? null" /></template>
    <UAlert v-if="invalidLink" role="alert" color="error" variant="subtle" icon="i-lucide-link-2-off" :title="t('appointments.book.states.invalidLink.title')" :description="t('appointments.book.states.invalidLink.body')" data-testid="book-invalid" />
    <div v-else-if="booking" class="grid gap-(--liwan-gap-card)">
      <div class="grid gap-2" data-testid="book-summary">
        <div class="flex items-center justify-between gap-2">
          <p class="min-w-0 break-words text-base font-semibold text-highlighted" data-testid="book-type">{{ booking.type_name }}</p>
          <SharedStatusBadge size="sm" :tone="stateTone[booking.state]" :label="t(`appointments.book.state.${booking.state}`)" data-testid="book-state" />
        </div>
        <p class="text-sm text-muted">
          {{ booking.company_name }} · {{ t('appointments.duration', { count: booking.duration_minutes }, booking.duration_minutes) }}
          <template v-if="booking.reference"> · <bdi dir="ltr" class="tabular-nums" data-testid="book-reference">{{ booking.reference }}</bdi></template>
        </p>
        <ClientOnly>
          <div v-if="scheduledRange && booking.state !== 'canceled'" class="grid gap-1">
            <p class="inline-flex items-center gap-1.5 text-sm font-medium text-highlighted" data-testid="book-when">
              <UIcon name="i-lucide-calendar-clock" class="size-4 shrink-0 text-primary" aria-hidden="true" />
              <span>{{ scheduledRange }}</span>
            </p>
            <p class="inline-flex items-center gap-1.5 text-xs text-muted" data-testid="book-timezone">
              <UIcon name="i-lucide-globe" class="size-3.5 shrink-0" aria-hidden="true" />
              <span>{{ t('appointments.book.timezoneNotice', { tz: timeZoneLabel }) }}</span>
            </p>
          </div>
        </ClientOnly>
        <p v-if="booking.videocall_location" class="text-sm" data-testid="book-videocall">
          <a v-if="videocallHref" :href="videocallHref" target="_blank" rel="noopener noreferrer" class="inline-flex items-center gap-1.5 text-primary hover:underline">
            <UIcon name="i-lucide-video" class="size-4 shrink-0" aria-hidden="true" />
            <span>{{ t('appointments.book.videocall') }}</span>
          </a>
          <span v-else class="inline-flex items-center gap-1.5 text-muted">
            <UIcon name="i-lucide-video" class="size-4 shrink-0" aria-hidden="true" />
            <span>{{ booking.videocall_location }}</span>
          </span>
        </p>
        <p v-if="booking.location" class="text-sm" data-testid="book-location">
          <a v-if="locationHref" :href="locationHref" target="_blank" rel="noopener noreferrer" class="inline-flex items-center gap-1.5 text-primary hover:underline">
            <UIcon name="i-lucide-map-pin" class="size-4 shrink-0" aria-hidden="true" />
            <span>{{ t('appointments.book.openMap') }}</span>
          </a>
          <span v-else class="inline-flex items-center gap-1.5 text-muted">
            <UIcon name="i-lucide-map-pin" class="size-4 shrink-0" aria-hidden="true" />
            <span>{{ booking.location }}</span>
          </span>
        </p>
        <div class="grid gap-0.5 text-sm text-muted">
          <p data-testid="book-requester">{{ booking.requester.name }}</p>
          <p v-if="booking.requester.phone || booking.requester.email" class="flex flex-wrap gap-x-3 gap-y-0.5 text-xs" data-testid="book-requester-contact">
            <bdi v-if="booking.requester.phone" dir="ltr" class="tabular-nums">{{ booking.requester.phone }}</bdi>
            <bdi v-if="booking.requester.email" dir="ltr">{{ booking.requester.email }}</bdi>
          </p>
        </div>
      </div>
      <UAlert v-if="actionNotice" role="status" color="success" variant="subtle" icon="i-lucide-circle-check" :title="actionNotice" data-testid="book-action-success" />
      <UButton
        v-if="canExportCalendar"
        type="button"
        color="neutral"
        variant="outline"
        size="lg"
        class="w-full justify-center"
        icon="i-lucide-calendar-plus"
        :disabled="!hydrated"
        :label="t('appointments.book.addToCalendar')"
        data-testid="book-add-calendar"
        @click="downloadCalendar"
      />
      <UAlert v-if="booking.state === 'canceled'" role="status" color="neutral" variant="subtle" icon="i-lucide-calendar-x" :title="t('appointments.book.states.canceled.title')" :description="t('appointments.book.states.canceled.body')" data-testid="book-canceled" />
      <UAlert v-else-if="!changeable" role="status" color="warning" variant="subtle" icon="i-lucide-lock" :title="t('appointments.book.states.locked.title')" :description="t('appointments.book.states.locked.body')" data-testid="book-locked" />
      <template v-else>
        <template v-if="booking.awaits_confirmation">
          <UAlert role="status" color="info" variant="subtle" icon="i-lucide-circle-help" :title="t('appointments.book.states.awaitsConfirmation.title')" :description="t('appointments.book.states.awaitsConfirmation.body')" data-testid="book-awaits" />
          <UButton type="button" size="xl" class="w-full justify-center" icon="i-lucide-check" :loading="actions.confirm.isPending.value" :disabled="!hydrated || working" :label="t('appointments.book.confirm')" data-testid="book-confirm" @click="confirm" />
        </template>
        <UButton
          v-if="booking.start && !rescheduleOpen"
          type="button"
          color="neutral"
          variant="outline"
          size="lg"
          class="w-full justify-center"
          icon="i-lucide-calendar-clock"
          :disabled="!hydrated || working"
          :label="t('appointments.book.rescheduleToggle')"
          data-testid="book-reschedule-toggle"
          @click="rescheduleOpen = true"
        />
        <!-- Days and times are the requester's own, so they are drawn in the browser, never on the server. -->
        <ClientOnly v-if="pickerShown">
          <div class="grid gap-(--liwan-gap-card)">
            <BookSlotPicker
              v-if="link"
              :link="link"
              :first-date="booking.first_bookable_date"
              :last-date="booking.last_bookable_date"
              :timezone="booking.timezone"
              :submit-label="t(booking.start ? 'appointments.book.reschedule' : 'appointments.book.schedule')"
              :pending="actions.schedule.isPending.value"
              @submit="schedule"
            />
            <UButton
              v-if="booking.start"
              type="button"
              color="neutral"
              variant="ghost"
              class="w-full justify-center"
              :disabled="!hydrated || working"
              :label="t('appointments.book.rescheduleCancel')"
              data-testid="book-reschedule-cancel"
              @click="rescheduleOpen = false"
            />
          </div>
          <template #fallback><SharedLoadingSkeleton /></template>
        </ClientOnly>
        <UAlert v-if="actionError" role="alert" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="actionError" data-testid="book-action-error" />
        <SharedInlineConfirm
          v-if="confirmingCancel"
          :title="t('appointments.book.cancelTitle')"
          :description="t('appointments.book.cancelBody')"
          :confirm-label="t('appointments.book.cancelConfirm')"
          :cancel-label="t('appointments.book.keep')"
          :pending="actions.cancel.isPending.value"
          :disabled="!hydrated || !canConfirmCancel"
          @cancel="dismissCancel"
          @confirm="cancel"
        >
          <URadioGroup
            v-if="needsReason"
            v-model="cancelReason"
            :items="reasonItems"
            :legend="t('appointments.book.cancelReason')"
            size="lg"
            :disabled="actions.cancel.isPending.value"
            data-testid="book-cancel-reason"
          />
        </SharedInlineConfirm>
        <UButton v-else type="button" color="error" variant="ghost" class="w-full justify-center" icon="i-lucide-calendar-x" :disabled="!hydrated || working" :label="t('appointments.book.cancel')" data-testid="book-cancel" @click="confirmingCancel = true" />
      </template>
      <SharedSubCard v-if="hasContact" tone="tinted" class="grid gap-2 text-sm" data-testid="book-company-contact">
        <p class="font-medium text-highlighted">{{ t('appointments.book.contactTitle') }}</p>
        <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
          <a v-if="booking.company_contact.phone" :href="`tel:${booking.company_contact.phone}`" class="inline-flex items-center gap-1.5 text-primary hover:underline" data-testid="book-company-phone">
            <UIcon name="i-lucide-phone" class="size-4 shrink-0" aria-hidden="true" />
            <bdi dir="ltr" class="tabular-nums">{{ booking.company_contact.phone }}</bdi>
          </a>
          <a v-if="booking.company_contact.email" :href="`mailto:${booking.company_contact.email}`" class="inline-flex items-center gap-1.5 text-primary hover:underline" data-testid="book-company-email">
            <UIcon name="i-lucide-mail" class="size-4 shrink-0" aria-hidden="true" />
            <bdi dir="ltr">{{ booking.company_contact.email }}</bdi>
          </a>
        </div>
      </SharedSubCard>
    </div>
    <div v-else-if="isError" class="grid gap-(--liwan-gap-card)">
      <UAlert role="alert" color="warning" variant="subtle" icon="i-lucide-cloud-off" :title="t(busy ? 'appointments.book.states.busy.title' : 'appointments.book.states.unavailable.title')" :description="t(busy ? 'appointments.book.states.busy.body' : 'appointments.book.states.unavailable.body')" data-testid="book-unavailable" />
      <UButton type="button" color="neutral" variant="outline" size="lg" class="w-full justify-center" icon="i-lucide-refresh-cw" :loading="isFetching" :disabled="!hydrated" :label="t('appointments.book.retry')" data-testid="book-retry" @click="() => refetch()" />
    </div>
    <SharedLoadingSkeleton v-else />
  </SharedStandalonePage>
</template>
