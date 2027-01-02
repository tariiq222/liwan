<script setup lang="ts">
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'
import { useCrmIntakes, usePatchCrmIntake } from '@/composables/crm/useCrmIntakes'
import { saveErrorMessage } from '@/utils/formFeedback'

// The lead intakes of the company: each is a way leads enter the CRM from outside, a server (secret key) or a web form
// (reached through a website). Creating opens the route-backed panel, editing opens the intake's page (which holds its
// keys or shows its websites); an intake is switched off, never deleted.
const props = defineProps<{ canEdit: boolean }>()
const route = useRoute()
const { t } = useI18n()
const hydrated = useHydrated()
const intakes = useCrmIntakes()
const save = usePatchCrmIntake()
const failure = ref<string | null>(null)
const rows = computed(() => intakes.data.value?.items ?? [])

async function setActive(id: number, revision: number, active: boolean) {
  if (!hydrated.value || !props.canEdit || save.isPending.value) return
  failure.value = null
  try {
    await save.mutateAsync({ id, body: { active, revision } })
  } catch (cause) {
    failure.value = (cause as { status?: number })?.status === 409
      ? t('crm.settings.intakes.conflict')
      : saveErrorMessage(cause, t('errors.generic'), t('errors.saveUncertain'))
    await intakes.refetch()
  }
}
</script>

<template>
  <SharedRecordSection id="intakes" variant="panel" class="liwan-settings-anchor" :title="t('crm.settings.intakes.title')" :description="t('crm.settings.intakes.hint')" data-testid="crm-intakes">
    <template #actions>
      <UButton
        v-if="canEdit"
        :to="{ path: '/settings/apps/crm/intakes/new', query: returnToQuery(route.fullPath) }"
        icon="i-lucide-plus"
        :disabled="!hydrated"
        :label="t('crm.settings.intakes.add')"
        data-testid="crm-intake-add"
      />
      <UBadge v-else color="neutral" variant="subtle" :label="t('app.viewOnly')" />
    </template>
    <UAlert v-if="failure" role="alert" color="error" variant="subtle" class="mb-2" :title="t('app.saveFailed')" :description="failure" data-testid="crm-intakes-error" />
    <SharedPageState empty-icon="i-lucide-inbox" :loading="intakes.isLoading.value" :error="intakes.data.value ? null : intakes.error.value" :empty="!rows.length" :empty-text="t('crm.settings.intakes.empty')" :empty-description="t('crm.settings.intakes.emptyHint')" @retry="intakes.refetch()">
      <ul class="flex flex-col divide-y divide-default">
        <li v-for="row in rows" :key="row.id" class="flex flex-wrap items-center justify-between gap-2 py-2" :data-testid="`crm-intake-${row.id}`">
          <div class="min-w-0 text-start">
            <NuxtLink :to="{ path: `/settings/apps/crm/intakes/${row.id}/edit`, query: returnToQuery(route.fullPath) }" class="truncate text-sm font-medium text-highlighted hover:underline">{{ row.name }}</NuxtLink>
            <p class="truncate text-sm text-muted">{{ t(`crm.settings.intakes.mode.${row.mode}`) }} · {{ row.source_name }}<span v-if="row.user_name"> · {{ row.user_name }}</span></p>
            <p class="text-sm text-muted" data-testid="crm-intake-purpose">{{ t('crm.settings.intakes.form.submissionPurpose') }}: {{ t(`crm.settings.intakes.purpose.${row.submission_purpose}`) }}</p>
          </div>
          <div class="flex items-center gap-2">
            <SharedStatusBadge size="sm" :tone="row.active ? 'success' : 'neutral'" :label="t(row.active ? 'crm.settings.intakes.active' : 'crm.settings.intakes.inactive')" />
            <UButton
              v-if="canEdit"
              :to="{ path: `/settings/apps/crm/intakes/${row.id}/edit`, query: returnToQuery(route.fullPath) }"
              color="neutral"
              variant="ghost"
              icon="i-lucide-pencil"
              size="xs"
              :disabled="!hydrated"
              :aria-label="t('app.edit')"
            />
            <USwitch
              v-if="canEdit"
              :model-value="row.active"
              :aria-label="t('crm.settings.intakes.activeSwitch', { name: row.name })"
              :disabled="!hydrated || save.isPending.value"
              @update:model-value="value => setActive(row.id, row.revision, value === true)"
            />
          </div>
        </li>
      </ul>
    </SharedPageState>
  </SharedRecordSection>
</template>
