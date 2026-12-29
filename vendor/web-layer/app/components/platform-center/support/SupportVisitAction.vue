<script setup lang="ts">
import ar from '../../../../i18n/locales/ar/platformCenterSupport.json'
import en from '../../../../i18n/locales/en/platformCenterSupport.json'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { supportVisitAccess, type SupportWorkspace } from '../../../utils/supportNavigation'

const props = defineProps<{ workspace: SupportWorkspace | null; current: boolean; expectedWorkspaceId?: string }>()
const { t } = useI18n({ useScope: 'local', inheritLocale: true, messages: { ar, en } })
const route = useRoute()
const { can } = useAccess()
const access = computed(() => supportVisitAccess({ ...props, canRead: can('platform_center.workspaces.read'), canEnter: can('platform_center.workspaces.support.enter') }))
const to = computed(() => access.value.to ? { path: access.value.to, query: { returnTo: safeReturnTo(route.fullPath, '/platform-center/workspaces', ['/platform-center/workspaces', '/platform-center/customers']) } } : undefined)
</script>

<template>
  <div class="flex flex-col items-start gap-1">
    <UButton :to="to" :disabled="!to" color="neutral" variant="outline" icon="i-lucide-headset" :label="t('platformCenterSupport.openVisit')" />
    <p v-if="access.reason" role="status" class="text-xs text-muted">{{ t(`platformCenterSupport.navigation.${access.reason}`) }}</p>
  </div>
</template>
