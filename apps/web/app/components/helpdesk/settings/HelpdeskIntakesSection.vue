<script setup lang="ts">
import type { Intake } from '@liwan/contracts'
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import { useUpdateHelpdeskIntake } from '@/composables/helpdesk/useHelpdeskIntake'
import { saveErrorMessage } from '@/utils/formFeedback'
import { HELPDESK_INTAKE_PRIORITY } from '../helpdeskStatus'

// The intakes: the doorways an integration key opens support tickets through. Creating opens the route-backed slideover,
// editing opens the edit page; an intake is switched off, never deleted, and a disabled one refuses its key.
const props = defineProps<{ rows: Intake[]; canEdit: boolean }>()
const route = useRoute()
const { t } = useI18n()
const hydrated = useHydrated()
const update = useUpdateHelpdeskIntake()
const failure = ref<string | null>(null)

async function toggle(row: Intake, enabled: boolean) {
  if (!hydrated.value || !props.canEdit || update.isPending.value) return
  failure.value = null
  try {
    await update.mutateAsync({ id: row.id, body: { enabled } })
  } catch (cause) {
    failure.value = saveErrorMessage(cause, t('helpdesk.settings.intakes.failed'), t('errors.saveUncertain'))
  }
}

const summary = (row: Intake) => [
  `${t('helpdesk.settings.intakes.team')}: ${row.team?.name ?? t('helpdesk.settings.intakes.fromSettings')}`,
  row.category ? `${t('helpdesk.settings.intakes.category')}: ${row.category.name}` : null,
  row.priority ? `${t('helpdesk.columns.priority')}: ${t(`helpdesk.priority.${HELPDESK_INTAKE_PRIORITY[row.priority]}`)}` : null,
].filter(Boolean).join(' · ')
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('helpdesk.settings.intakes.title')" data-testid="helpdesk-settings-intakes">
    <template #actions>
      <UButton
        v-if="props.canEdit"
        :to="{ path: '/settings/apps/helpdesk/intakes/new', query: returnToQuery(route.fullPath) }"
        icon="i-lucide-plus"
        :disabled="!hydrated"
        :label="t('helpdesk.settings.intakes.add')"
        data-testid="helpdesk-intake-add"
      />
      <UBadge v-else color="neutral" variant="subtle" :label="t('app.viewOnly')" />
    </template>
    <UAlert
      v-if="failure"
      role="alert"
      color="error"
      variant="subtle"
      class="mb-2"
      :title="t('app.saveFailed')"
      :description="failure"
      data-testid="helpdesk-intakes-error"
    />
    <SharedEmptyState v-if="!props.rows.length" :title="t('helpdesk.settings.intakes.empty')" />
    <ul v-else class="flex flex-col divide-y divide-default">
      <li v-for="row in props.rows" :key="row.id" class="flex flex-wrap items-center justify-between gap-2 py-2" :data-testid="`helpdesk-intake-${row.id}`">
        <div class="min-w-0">
          <p class="truncate text-sm font-medium text-highlighted">{{ row.name }}</p>
          <p class="truncate text-sm text-muted">{{ summary(row) }}</p>
        </div>
        <div class="flex items-center gap-2">
          <SharedStatusBadge v-if="!row.enabled" tone="neutral" :label="t('helpdesk.settings.intakes.disabled')" size="sm" />
          <UButton
            v-if="props.canEdit"
            :to="{ path: `/settings/apps/helpdesk/intakes/${row.id}/edit`, query: returnToQuery(route.fullPath) }"
            color="neutral"
            variant="ghost"
            icon="i-lucide-pencil"
            size="xs"
            :disabled="!hydrated"
            :aria-label="t('app.edit')"
          />
          <USwitch
            v-if="props.canEdit"
            :model-value="row.enabled"
            :aria-label="t('helpdesk.settings.intakes.enabled')"
            :disabled="!hydrated || update.isPending.value"
            @update:model-value="value => toggle(row, value === true)"
          />
        </div>
      </li>
    </ul>
  </SharedRecordSection>
</template>
