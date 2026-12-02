<script setup lang="ts">
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import AppointmentResourcesList from '@/components/appointments/AppointmentResourcesList.vue'

const { t } = useI18n()
const route = useRoute()
const { can } = useAccess()
const listRef = ref<InstanceType<typeof AppointmentResourcesList> | null>(null)

const allowed = computed(() => can('appointments.bookings.read'))
const createTo = computed(() => allowed.value && can('appointments.bookings.manage')
  ? { path: '/appointments/resources/new', query: returnToQuery(route.fullPath) }
  : undefined)
const countTags = computed(() => listRef.value?.hasData
  ? [{ label: t('appointments.resources.countTag', { count: listRef.value.total }, listRef.value.total), kind: 'count' as const }]
  : [])
</script>

<template>
  <SharedListPage
    :title="t('appointments.resources.title')"
    :tags="countTags"
    :create-to="createTo"
    :create-label="t('appointments.resources.new')"
    create-test-id="appointment-resources-new"
  >
    <SharedForbiddenState v-if="!allowed" :description="t('errors.pageForbidden')" />
    <AppointmentResourcesList v-else ref="listRef" />
  </SharedListPage>
</template>
