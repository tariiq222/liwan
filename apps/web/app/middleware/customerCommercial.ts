// 404 unless the customer commercial feature is switched on (non_saas builds never enable it), and in a demo workspace,
// which has no subscription.
export default defineNuxtRouteMiddleware(() => {
  const flag = useRuntimeConfig().public.customerCommercialEnabled
  // `immediate: false`: the public commercial pages must not ask /api/v1/me for an anonymous visitor.
  const { me } = useMe({ immediate: false })
  if (String(flag) !== 'true' || me.value?.platform?.is_demo) return abortNavigation(createError({ statusCode: 404, statusMessage: 'Not Found' }))
})
