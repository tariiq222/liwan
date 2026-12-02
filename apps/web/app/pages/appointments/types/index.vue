<script setup lang="ts">
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import AppointmentTypesList from '@/components/appointments/AppointmentTypesList.vue'

const { t } = useI18n()
const route = useRoute()
const { can } = useAccess()
const listRef = ref<InstanceType<typeof AppointmentTypesList> | null>(null)

const allowed = computed(() => can('appointments.bookings.read'))
const createTo = computed(() => allowed.value && can('appointments.bookings.manage')
  ? { path: '/appointments/types/new', query: returnToQuery(route.fullPath) }
  : undefined)
const countTags = computed(() => listRef.value?.hasData
  ? [{ label: t('appointments.types.countTag', { count: listRef.value.total }, listRef.value.total), kind: 'count' as const }]
  : [])
</script>

<template>
  <SharedListPage
    :title="t('appointments.types.title')"
    :tags="countTags"
    :create-to="createTo"
    :create-label="t('appointments.types.new')"
    create-test-id="appointment-types-new"
  >
    <SharedForbiddenState v-if="!allowed" :description="t('errors.pageForbidden')" />
    <AppointmentTypesList v-else ref="listRef" />
  </SharedListPage>
</template>
