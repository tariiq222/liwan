<script setup lang="ts">
import HrLeaveList from '@/components/hr/LeaveList.vue'
const route = useRoute()
const isListRoute = computed(() => {
  const path = route.path.replace(/\/+$/, '') || '/'
  return path === '/hr/leave' || path === '/hr/leave/allocations/new'
})
</script>

<template>
  <HrLeaveList v-if="isListRoute" />
  <NuxtPage />
</template>
