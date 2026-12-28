<script setup lang="ts">
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import InboxCannedRepliesSection from '@/components/inbox/InboxCannedRepliesSection.vue'
import InboxCannedReplyForm from '@/components/inbox/InboxCannedReplyForm.vue'

// Add a canned reply: the route-backed create panel over the canned replies list.
const DEFAULT_BACK_TO = '/inbox/canned-replies'
const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const { can } = useAccess()
const canManage = computed(() => can('inbox.settings.manage'))
const backTo = computed(() => safeReturnTo(route.query.returnTo, DEFAULT_BACK_TO, ['/inbox/canned-replies']))
</script>

<template>
  <SharedRecordPage :title="t('inbox.settings.canned.title')" hide-header>
    <InboxCannedRepliesSection v-if="canManage" />
  </SharedRecordPage>
  <SharedActionModal size="md" :title="t('inbox.settings.canned.add')" :description="t('inbox.settings.canned.hint')" :back-to="backTo">
    <InboxCannedReplyForm v-if="canManage" @done="router.replace(backTo)" @cancel="router.push(backTo)" />
    <SharedForbiddenState v-else />
  </SharedActionModal>
</template>
