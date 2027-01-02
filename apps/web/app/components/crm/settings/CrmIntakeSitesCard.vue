<script setup lang="ts">
import type { CrmIntake } from '@liwan/contracts'
import { useIntegrationSites } from '@/composables/useIntegrationSites'
import { useIntegrationSitesAccess } from '@/composables/useIntegrationSitesAccess'
import { crmIntakeSiteForms } from '@/utils/crmIntake'

// The websites whose forms send to one web-form intake. The key, the human check and the per-visitor limit belong to
// the website, so each row opens the website's own page. Reading needs integrations.read; adding one needs
// integrations.manage. A form that sends nothing now stays listed and says why. The card is hidden while websites are
// outside the plan.

const props = defineProps<{ intake: CrmIntake }>()
const { t } = useI18n()
const { included, canRead, canManage } = useIntegrationSitesAccess()
const sites = useIntegrationSites(canRead)
const forms = computed(() => crmIntakeSiteForms(sites.data.value?.items ?? [], props.intake.id))
</script>

<template>
  <SharedRecordSection v-if="included" id="sites" variant="panel" :title="t('crm.settings.intakes.sites.title')" :description="t('crm.settings.intakes.sites.hint')" data-testid="crm-intake-sites">
    <SharedForbiddenState v-if="!canRead" :description="t('crm.settings.intakes.sites.forbidden')" />
    <SharedPageState v-else empty-icon="i-lucide-globe" :loading="sites.isLoading.value" :error="sites.data.value ? null : sites.error.value" :empty="forms.length === 0" :empty-text="t('crm.settings.intakes.sites.empty')" :empty-description="t('crm.settings.intakes.sites.emptyHint')" @retry="sites.refetch()">
      <ul class="divide-y divide-default text-start" data-testid="crm-intake-site-list">
        <li v-for="form in forms" :key="`${form.siteId}-${form.formName}`" class="flex min-w-0 flex-wrap items-center justify-between gap-2 py-3" :data-testid="`crm-intake-site-${form.siteId}-${form.formName}`">
          <div class="min-w-0">
            <div class="flex min-w-0 flex-wrap items-center gap-2">
              <p class="truncate text-sm font-medium text-highlighted">{{ form.siteName }}</p>
              <SharedStatusBadge v-if="form.stopped" size="sm" tone="neutral" :label="t(`crm.settings.intakes.sites.stopped.${form.stopped}`)" />
            </div>
            <p class="text-sm text-muted">{{ t('crm.settings.intakes.sites.form', { name: form.formName }) }}</p>
          </div>
          <UButton :to="`/settings/integrations/sites/${form.siteId}`" color="neutral" variant="outline" size="sm" :label="t('crm.settings.intakes.sites.open')" />
        </li>
      </ul>
      <template v-if="canManage" #emptyAction>
        <UButton to="/settings/integrations/sites/new" color="primary" icon="i-lucide-plus" :label="t('crm.settings.intakes.sites.create')" data-testid="crm-intake-site-new" />
      </template>
    </SharedPageState>
  </SharedRecordSection>
</template>
