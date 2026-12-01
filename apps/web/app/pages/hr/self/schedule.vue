<script setup lang="ts">
definePageMeta({ path: '/account/schedule' })
import ShiftAssignmentTable from '@/components/hr/shifts/ShiftAssignmentTable.vue'
import ShiftWeekGrid from '@/components/hr/shifts/ShiftWeekGrid.vue'
import { weekStartOf } from '@/components/hr/shifts/shiftWeek'
const { t } = useI18n()
const profile = useMyHrProfile()
const assignments = useMyHrShiftAssignments(computed(() => !!profile.data.value))
const settings = useHrShiftSettings(computed(() => !!profile.data.value), { mine: true })
const week = useMyHrShiftWeek(
  computed(() => (settings.data.value ? weekStartOf(settings.data.value.today) : '')),
  computed(() => !!profile.data.value),
)
const weeks = computed(() => (week.data.value ? [week.data.value] : []))
const items = computed(() => assignments.data.value?.items ?? [])
const weekLoading = computed(() => settings.isLoading.value || week.isLoading.value)
const weekError = computed(() => settings.error.value ?? week.error.value)
function retryWeek() {
  if (settings.error.value) void settings.refetch()
  else void week.refetch()
}
</script>

<template>
  <SharedListPage :title="t('hr.self.schedule')" back-to="/account" :back-label="t('nav.account')">
    <SharedPageState :loading="profile.isLoading.value" :error="profile.error.value" @retry="profile.refetch">
      <SharedEmptyState icon="i-lucide-user-x" v-if="profile.data.value === null" bordered :title="t('hr.self.noEmployee')" :description="t('hr.self.noEmployeeHint')" />
    </SharedPageState>
    <div v-if="profile.data.value" class="liwan-page-stack">
      <SharedRecordSection :title="t('hrShifts.myWeek')">
        <SharedListCard>
          <SharedPageState :loading="weekLoading" :error="weekError" @retry="retryWeek">
            <ShiftWeekGrid v-if="weeks.length" :weeks="weeks" :caption="t('hrShifts.myWeek')" :show-employee="false" />
          </SharedPageState>
        </SharedListCard>
      </SharedRecordSection>
      <SharedRecordSection :title="t('hrShifts.myAssignments')">
        <SharedListCard>
          <SharedPageState :loading="assignments.isLoading.value" :error="assignments.error.value" @retry="assignments.refetch">
            <SharedEmptyState icon="i-lucide-calendar-clock" v-if="!items.length" class="m-(--liwan-card-pad-dense)" :title="t('hrShifts.emptyMine')" :description="t('hrShifts.emptyMineHint')" />
            <ShiftAssignmentTable v-else :assignments="items" :caption="t('hrShifts.myAssignments')" />
          </SharedPageState>
        </SharedListCard>
      </SharedRecordSection>
    </div>
  </SharedListPage>
</template>
