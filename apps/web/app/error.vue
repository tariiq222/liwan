<script setup lang="ts">
import type { NuxtError } from '#app'
import { ar, en } from '@nuxt/ui/locale'
import { createReusableTemplate } from '@vueuse/core'
import { htmlAttrsFor } from '@/utils/appearance'
import { canReach, disabledSectionForPath, firstAllowedPath } from '@/utils/accessPolicy'
import { lockedApplicationView } from '@/utils/lockedApplication'
import { useCustomerCapabilities } from '@/composables/useSubscription'
import SessionQueryProvider from '@/components/shell/SessionQueryProvider'
import { useSessionQueryScope } from '@/lib/sessionQueryScope'

// Nuxt renders this file instead of the app for unknown routes and uncaught
// errors. A signed-in user gets the error inside the shell layout (rail, header, sidebar);
// without an identity the shell cannot be built, so a standalone card is the fallback. Either
// way it keeps the product's language, direction and brand instead of Nuxt's English page.
const props = defineProps<{ error: NuxtError }>()
const { t, locale, localeProperties } = useI18n()
const { branding } = useBranding()
const { mode, fontSize } = useAppearance()

const { me } = useMe()
const route = useRoute()
const status = computed(() => props.error.statusCode)
const forbidden = computed(() => status.value === 403)
const notFound = computed(() => status.value === 404)
// A page the plan closes (not included, or read-only) is not a permission problem: it names the plan.
const planCode = computed(() => {
  const code = (props.error.data as { code?: unknown } | undefined)?.code
  return forbidden.value && (code === 'feature_not_included' || code === 'tenant_read_only') ? code : null
})
// A section the company switched off in its own settings is not a plan or permission problem: it says so and points the manager to the switch.
const sectionDisabled = computed(() => {
  const code = (props.error.data as { code?: unknown } | undefined)?.code
  return forbidden.value && code === 'section_disabled' && me.value ? disabledSectionForPath(me.value, route.path) : null
})
const sectionCanManage = computed(() => Boolean(sectionDisabled.value && canReach(me.value, sectionDisabled.value.capability)))
const title = computed(() => t(sectionDisabled.value ? 'errors.sectionDisabled.title' : planCode.value ? 'errors.pageUnavailableTitle' : forbidden.value ? 'errors.pageForbiddenTitle' : notFound.value ? 'errors.pageNotFoundTitle' : 'errors.pageErrorTitle'))
const demoRestricted = computed(() => forbidden.value && (props.error.data as { code?: unknown } | undefined)?.code === 'demo_action_disabled')
const description = computed(() => t(demoRestricted.value ? 'errors.codes.demo_action_disabled' : planCode.value ? `errors.codes.${planCode.value}` : forbidden.value ? 'errors.forbidden' : notFound.value ? 'errors.pageNotFound' : 'errors.pageError'))
const hint = computed(() => (forbidden.value && !planCode.value && !demoRestricted.value ? t('errors.pageForbidden') : undefined))
// Only an unexpected failure may pass on a second try; a missing or forbidden page stays the same.
const canRetry = computed(() => !forbidden.value && !notFound.value)
// A signed-in user keeps the rail, header and sidebar around the error; sign-in and outage errors have no identity to build them from.
// This file replaces the app, so the shell's sidebar and top bar (which read counts through vue-query) need the session's query client here too.
const queryOwner = useSessionQueryScope().current
// A closed application names itself and the way forward; the view needs the identity and the failed route.
const { can, vendorSupport } = useCustomerCapabilities()
const locked = computed(() => (planCode.value && me.value ? lockedApplicationView(me.value, route.path, planCode.value, can('subscription.manage')) : null))
const lockedApplicationName = computed(() => (locked.value?.labelKey ? t(locked.value.labelKey) : null))
const productName = computed(() => branding.value?.name ?? t('app.productName'))

useHead(() => ({
  title: `${title.value} · ${productName.value}`,
  htmlAttrs: htmlAttrsFor({ mode: mode.value, fontSize: fontSize.value, lang: locale.value, dir: localeProperties.value.dir ?? 'rtl' }),
}))

const icon = computed(() => (forbidden.value ? 'i-lucide-lock' : notFound.value ? 'i-lucide-file-question' : 'i-lucide-triangle-alert'))
const hydrated = useHydrated()
const canGoBack = computed(() => hydrated.value && window.history.length > 1)
// The same body in the shell and on the standalone card.
const [DefineBody, ReuseBody] = createReusableTemplate<{ heading: boolean }>()

function goHome() {
  // `/` resolves to the first section the user may open (pages/index.vue); a signed-in user goes there directly.
  void clearError({ redirect: me.value ? firstAllowedPath(me.value) : '/' })
}
function retry() {
  // A full reload of the same address, so the failed render and its data are requested again.
  reloadNuxtApp()
}
function goBack() {
  void clearError().then(() => window.history.back())
}
</script>

<template>
  <UApp :locale="locale === 'ar' ? ar : en">
    <DefineBody v-slot="{ heading }">
      <SubscriptionLockedApplication v-if="locked" :application="lockedApplicationName" :cause="locked.cause" :audience="locked.audience" :data-path="locked.dataPath" :vendor-support="vendorSupport" :heading="heading" />
      <section v-else-if="sectionDisabled" class="mx-auto grid max-w-md justify-items-center gap-3 py-12 text-center" data-testid="section-disabled">
        <UIcon name="i-lucide-toggle-left" class="size-8 text-muted" aria-hidden="true" />
        <h1 v-if="heading" class="text-xl font-semibold text-highlighted">{{ t('errors.sectionDisabled.title') }}</h1>
        <p class="text-sm text-default">{{ t('errors.sectionDisabled.body', { name: t(sectionDisabled.labelKey) }) }}</p>
        <p class="text-sm text-muted">{{ t(sectionCanManage ? 'errors.sectionDisabled.manager' : 'errors.sectionDisabled.other') }}</p>
        <div class="mt-2 flex flex-wrap justify-center gap-2">
          <UButton v-if="sectionCanManage" size="lg" icon="i-lucide-settings" :label="t('errors.sectionDisabled.open')" @click="clearError({ redirect: sectionDisabled.settingsTo })" />
          <UButton size="lg" icon="i-lucide-house" color="neutral" variant="outline" :label="t('errors.goHome')" @click="goHome" />
        </div>
      </section>
      <section v-else class="mx-auto grid max-w-md justify-items-center gap-3 py-12 text-center" data-testid="app-error">
        <UIcon :name="icon" class="size-8 text-muted" aria-hidden="true" />
        <h1 v-if="heading" class="text-xl font-semibold text-highlighted">{{ title }}</h1>
        <p class="text-sm text-default">{{ description }}</p>
        <p v-if="hint" class="text-sm text-muted">{{ hint }}</p>
        <p class="text-xs text-muted">{{ t('errors.code', { code: '' }) }}<span dir="ltr">{{ status }}</span></p>
        <div class="mt-2 flex flex-wrap justify-center gap-2">
          <UButton v-if="canRetry" size="lg" icon="i-lucide-rotate-cw" :label="t('app.retry')" :disabled="!hydrated" @click="retry" />
          <UButton size="lg" icon="i-lucide-house" :color="canRetry ? 'neutral' : 'primary'" :variant="canRetry ? 'outline' : 'solid'" :label="t('errors.goHome')" @click="goHome" />
          <UButton v-if="canGoBack" size="lg" color="neutral" variant="outline" :label="t('errors.goBack')" @click="goBack" />
        </div>
      </section>
    </DefineBody>
    <!-- A signed-in user keeps the rail, header and sidebar around the error. -->
    <SessionQueryProvider v-if="me" :key="queryOwner.generation" :owner="queryOwner">
      <NuxtLayout name="default">
        <ReuseBody :heading="true" />
      </NuxtLayout>
    </SessionQueryProvider>
    <SharedStandalonePage v-else :title="title">
      <ReuseBody :heading="false" />
    </SharedStandalonePage>
  </UApp>
</template>
