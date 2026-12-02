<script setup lang="ts">
import type { AppointmentBookingState } from '@liwan/contracts'
import { localIsoDay } from '@liwan/ui/app/utils/formatDate'
import { kpiLink } from '@liwan/ui/app/utils/kpiLink'
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import AppointmentsBookingList from '@/components/appointments/AppointmentsBookingList.vue'
import { useAppointmentListKpis } from '@/composables/appointments/useAppointmentKpis'
import { parseOffset } from '@/utils/routeQuery'

const { t } = useI18n()
const route = useRoute()
const { can } = useAccess()
const hydrated = useHydrated()
const { shown: kpisShown } = useKpiVisibility()

const listRef = ref<InstanceType<typeof AppointmentsBookingList> | null>(null)

const day = computed(() => {
  const value = route.query.day
  return typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value) ? value : localIsoDay()
})
const state = computed<AppointmentBookingState | undefined>(() => {
  const value = route.query.state
  return value === 'pending' || value === 'scheduled' || value === 'confirmed' || value === 'canceled' ? value : undefined
})
const typeId = computed(() => {
  const value = Number(route.query.type_id)
  return Number.isSafeInteger(value) && value > 0 ? value : undefined
})

const allowed = computed(() => can('appointments.bookings.read'))
const canRead = computed(() => hydrated.value && allowed.value)

const kpis = useAppointmentListKpis(
  () => ({ day: day.value, type_id: typeId.value }),
  computed(() => canRead.value && kpisShown.value),
  { wholeDay: computed(() => !state.value), total: computed(() => listRef.value?.hasData ? listRef.value.total : undefined) },
)

const countTags = computed(() => listRef.value?.hasData
  ? [{ label: t('appointments.list.countTag', { count: listRef.value.displayTotal }, listRef.value.displayTotal), kind: 'count' as const }]
  : [])

const listReturnTo = computed(() => kpiLink('/appointments', {
  day: typeof route.query.day === 'string' ? route.query.day : undefined,
  state: state.value,
  type_id: typeId.value,
  q: typeof route.query.q === 'string' ? route.query.q.trim() || undefined : undefined,
  offset: parseOffset(route.query.offset) || undefined,
}))

const createTo = computed(() => allowed.value && can('appointments.bookings.manage')
  ? { path: '/appointments/new', query: returnToQuery(listReturnTo.value) }
  : undefined)
</script>

<template>
  <SharedListPage
    :title="t('appointments.title')"
    :tags="countTags"
    :create-to="createTo"
    :create-label="t('appointments.list.new')"
    create-test-id="appointments-new"
  >
    <template v-if="allowed" #kpis>
      <SharedKpiStrip
        v-if="hydrated && kpisShown"
        :tiles="kpis.tiles.value"
        :loading="kpis.loading.value"
        :label="t('appointments.kpi.label')"
        data-testid="appointments-kpi-strip"
      />
    </template>
    <SharedForbiddenState v-if="!allowed" :description="t('errors.pageForbidden')" />
    <AppointmentsBookingList v-else ref="listRef" />
  </SharedListPage>
</template>
