<script setup lang="ts">
import { useDemoSiteUrls } from '@/composables/useDemoSiteUrls'
import { errorCode } from '~/components/auth/loginFlow'

// The one-time link into a demo workspace: `/demo/enter#token=…`. The token leaves the address before anything else
// runs, is held only for the one request that exchanges it, and is never shown, stored or logged. The server finishes
// the sign-in, so success is a full load of `/`, which keeps no state of this public page.
definePageMeta({ access: 'public', layout: false })

const FAILURE_KEYS = { failed: 'demo.enter.failed', expired: 'auth.demoExpired', unavailable: 'demo.enter.unavailable' } as const

const { t } = useI18n()
const router = useRouter()
const demoSite = useDemoSiteUrls()
const state = ref<'entering' | keyof typeof FAILURE_KEYS>('entering')

useHead(() => ({ title: `${t('demo.enter.title')} — ${t('app.productName')}` }))

onMounted(async () => {
  const token = new URLSearchParams(window.location.hash.slice(1)).get('token')
  const address = window.location.pathname + window.location.search
  // vue-router keeps the full address, fragment included, in the history state, and in its own current route.
  window.history.replaceState({ ...window.history.state, current: address }, '', address)
  void router.replace(address)
  if (!token) {
    state.value = 'failed'
    return
  }
  try {
    await $fetch('/api/commercial/demo/enter', { method: 'POST', body: { token }, retry: 0 })
    window.location.assign('/')
  } catch (error) {
    const code = errorCode(error)
    state.value = code === 'invalid_handoff' ? 'failed' : code === 'demo_expired' ? 'expired' : 'unavailable'
  }
})
</script>

<template>
  <SharedStandalonePage :title="t('demo.enter.title')">
    <div v-if="state === 'entering'" class="grid justify-items-center">
      <SharedSaduLoader :label="t('demo.enter.entering')" />
    </div>
    <div v-else class="grid gap-4">
      <UAlert role="alert" color="warning" variant="subtle" :title="t(FAILURE_KEYS[state])" />
      <UButton v-if="demoSite.siteUrl" :to="demoSite.siteUrl" external size="xl" class="w-full justify-center" :label="t('demo.siteLink')" />
    </div>
  </SharedStandalonePage>
</template>
