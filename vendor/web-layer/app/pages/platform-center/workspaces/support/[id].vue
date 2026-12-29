<script setup lang="ts">
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { useHydrated } from '@liwan/ui/app/composables/useHydrated'
import ar from '../../../../../i18n/locales/ar/platformCenterSupport.json'
import en from '../../../../../i18n/locales/en/platformCenterSupport.json'
import { createSupportLaunch, supportLaunchAllowed, validSupportReason, submitSupportEntry, type SupportLaunchPhase } from '../../../../utils/supportLaunch'

// Local, vendor-owned messages make the standalone layer usable without replacing the customer's global messages.
const { t } = useI18n({ useScope: 'local', inheritLocale: true, messages: { ar, en } })
useHead(() => ({ title: t('platformCenterSupport.title') }))
const route = useRoute()
const { can } = useAccess()
const { me } = useMe()
const backTo = computed(() => safeReturnTo(route.query.returnTo, '/platform-center/workspaces', ['/platform-center/workspaces', '/platform-center/customers']))
const backLabel = computed(() => {
  const path = backTo.value.split(/[?#]/, 1)[0]!
  const key = path.startsWith('/platform-center/customers/') ? 'customer' : path === '/platform-center/customers' ? 'customers' : path.startsWith('/platform-center/workspaces/') ? 'workspace' : 'workspaces'
  return t(`platformCenterSupport.back.${key}`)
})
const hydrated = useHydrated()
const reason = ref('')
const phase = ref<SupportLaunchPhase>('idle')
const context = computed(() => ({
  ownerKey: JSON.stringify([me.value?.id, me.value?.company.id]),
  workspaceId: typeof route.params.id === 'string' ? route.params.id : '',
  hydrated: hydrated.value,
  canRead: can('platform_center.workspaces.read'),
  canEnter: can('platform_center.workspaces.support.enter'),
}))
const permitted = computed(() => supportLaunchAllowed({ ...context.value, hydrated: true }))
const busy = computed(() => phase.value === 'issuing' || phase.value === 'transferring')
const launch = createSupportLaunch({
  context: () => context.value,
  issue: body => $fetch('/api/platform-center/support/issue', { method: 'POST', body, credentials: 'same-origin', cache: 'no-store', retry: 0, timeout: 10_000 }),
  submit: ticket => submitSupportEntry(ticket, document),
  phase: value => { phase.value = value },
})
watch(context, () => { launch.invalidate(); reason.value = '' }, { flush: 'sync' })
onBeforeUnmount(() => launch.dispose())
</script>

<template>
  <SharedRecordPage :title="t('platformCenterSupport.title')" :back-to="backTo" :back-label="backLabel">
    <UAlert v-if="!permitted" color="error" variant="subtle" role="alert" :title="t('platformCenterSupport.denied')" />
    <SharedRecordSection v-else :title="t('platformCenterSupport.details')" :description="t('platformCenterSupport.description')" variant="panel">
      <form class="space-y-4" @submit.prevent="launch.start(reason)">
        <p class="text-sm text-muted">{{ t('platformCenterSupport.ticketNotice') }}</p>
        <UFormField :label="t('platformCenterSupport.workspace')">
          <bdi dir="ltr" class="break-all text-sm">{{ context.workspaceId }}</bdi>
        </UFormField>
        <UFormField :label="t('platformCenterSupport.reason')" :help="t('platformCenterSupport.reasonHelp')" required>
          <UTextarea v-model="reason" name="reason" :maxlength="500" :disabled="!hydrated || busy" required class="w-full" />
        </UFormField>
        <UAlert v-if="phase === 'failed'" color="error" variant="subtle" role="alert" :title="t('platformCenterSupport.failed')" />
        <p v-if="phase === 'transferring'" role="status" class="text-sm text-muted">{{ t('platformCenterSupport.transferring') }}</p>
        <UButton type="submit" :loading="busy" :disabled="!hydrated || busy || !validSupportReason(reason)" :label="t('platformCenterSupport.action')" />
      </form>
    </SharedRecordSection>
  </SharedRecordPage>
</template>
