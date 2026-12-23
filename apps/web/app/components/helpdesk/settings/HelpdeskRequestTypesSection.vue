<script setup lang="ts">
import type { RequestType } from '@liwan/contracts'
import { returnToQuery } from '@liwan/ui/app/utils/safeReturnTo'

// The five kinds of request a product can send: the team each one goes to and the next step the sender shows its user.
// A tenant words each kind; the kinds themselves are fixed by the integration contract, so there is nothing to add.
const props = defineProps<{ rows: RequestType[]; canEdit: boolean }>()
const route = useRoute()
const { t } = useI18n()
const hydrated = useHydrated()
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('helpdesk.settings.requestTypes.title')" data-testid="helpdesk-settings-request-types">
    <template v-if="!props.canEdit" #actions>
      <UBadge color="neutral" variant="subtle" :label="t('app.viewOnly')" />
    </template>
    <ul class="flex flex-col divide-y divide-default">
      <li v-for="row in props.rows" :key="row.code" class="flex flex-wrap items-center justify-between gap-2 py-2" :data-testid="`helpdesk-request-type-${row.code}`">
        <div class="min-w-0">
          <p class="truncate text-sm font-medium text-highlighted">{{ t(`helpdesk.requestTypes.${row.code}`) }}</p>
          <p class="truncate text-sm text-muted">{{ t('helpdesk.settings.requestTypes.team') }}: {{ row.team?.name ?? t('helpdesk.settings.intakes.fromSettings') }}</p>
          <p class="truncate text-sm text-muted">{{ row.next_step_ar }}</p>
          <p class="truncate text-sm text-muted" dir="ltr">{{ row.next_step_en }}</p>
        </div>
        <UButton
          v-if="props.canEdit"
          :to="{ path: `/settings/apps/helpdesk/request-types/${row.code}/edit`, query: returnToQuery(route.fullPath) }"
          color="neutral"
          variant="ghost"
          icon="i-lucide-pencil"
          size="xs"
          :disabled="!hydrated"
          :aria-label="t('app.edit')"
        />
      </li>
    </ul>
  </SharedRecordSection>
</template>
