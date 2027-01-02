<script setup lang="ts">
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import CrmIntakeForm from '@/components/crm/settings/CrmIntakeForm.vue'
import CrmIntakeKeysCard from '@/components/crm/settings/CrmIntakeKeysCard.vue'
import CrmIntakeSitesCard from '@/components/crm/settings/CrmIntakeSitesCard.vue'
import CrmIntakeSnippetCard from '@/components/crm/settings/CrmIntakeSnippetCard.vue'
import { useCrmIntake } from '@/composables/crm/useCrmIntakes'
import { queryPositiveInt } from '@/utils/routeQuery'

// One lead intake as a page: its settings, then for a server intake the keys that post to it, or for a web form the
// websites that send to it and the snippet to paste into one. Reading needs crm.settings.read; the form needs
// crm.settings.manage.
const DEFAULT_BACK_TO = '/settings/apps/crm#intakes'
const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const canRead = computed(() => can('crm.settings.read'))
const canManage = computed(() => can('crm.settings.manage'))
const id = computed(() => queryPositiveInt(route.params.id))
const backTo = computed(() => safeReturnTo(route.query.returnTo, DEFAULT_BACK_TO, ['/settings/apps/crm']))
const intake = useCrmIntake(id, canRead)
const loading = computed(() => id.value !== null && intake.isPending.value)
const error = computed(() => (id.value === null ? { status: 404 } : intake.error.value))

function retry() {
  if (hydrated.value) void intake.refetch()
}
</script>

<template>
  <SharedPageContainer>
    <SharedPageHeader :title="intake.data.value?.name ?? t('crm.settings.intakes.editTitle')" :back-to="backTo" :back-label="t('crm.settings.intakes.title')" />
    <SharedForbiddenState v-if="!canRead" :description="t('errors.forbidden')" />
    <SharedPageState v-else :loading="loading" :error="intake.data.value ? null : error" @retry="retry">
      <div v-if="intake.data.value" class="grid gap-(--liwan-gap-card)">
        <CrmIntakeForm v-if="canManage" :intake="intake.data.value" @reload="intake.refetch()" @cancel="router.push(backTo)" />
        <UAlert v-else color="info" variant="subtle" icon="i-lucide-lock" :title="t('app.viewOnly')" :description="t('crm.settings.intakes.form.purposeSummary', { purpose: t(`crm.settings.intakes.purpose.${intake.data.value.submission_purpose}`) })" />
        <CrmIntakeKeysCard v-if="intake.data.value.mode === 'server'" :intake="intake.data.value" />
        <template v-else>
          <CrmIntakeSitesCard :intake="intake.data.value" />
          <CrmIntakeSnippetCard :intake="intake.data.value" />
        </template>
      </div>
    </SharedPageState>
  </SharedPageContainer>
</template>
