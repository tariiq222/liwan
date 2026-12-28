<script setup lang="ts">
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import InboxDepartmentForm from '@/components/inbox/InboxDepartmentForm.vue'

// Add a department: the route-backed create panel over the inbox settings page.
const DEFAULT_BACK_TO = '/settings/apps/inbox?tab=basics#departments'
const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const { can } = useAccess()
const canManage = computed(() => can('inbox.settings.manage'))
const backTo = computed(() => safeReturnTo(route.query.returnTo, DEFAULT_BACK_TO, ['/settings/apps/inbox']))
</script>

<template>
  <SharedActionModal size="md" :title="t('inbox.settings.departments.add')" :description="t('inbox.settings.departments.hint')" :back-to="backTo">
    <InboxDepartmentForm v-if="canManage" @done="router.replace(backTo)" @cancel="router.push(backTo)" />
    <SharedForbiddenState v-else />
  </SharedActionModal>
</template>
