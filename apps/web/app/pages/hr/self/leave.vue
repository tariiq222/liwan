<script setup lang="ts">
definePageMeta({ path: '/account/leave' })
import HrLeaveList from '@/components/hr/LeaveList.vue'
const route = useRoute()
const isListRoute = computed(() => {
  const path = route.path.replace(/\/+$/, '') || '/'
  return path === '/account/leave' || path === '/account/leave/new'
})
</script>

<template>
  <HrLeaveList v-if="isListRoute" personal />
  <NuxtPage />
</template>
