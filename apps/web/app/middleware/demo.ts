// The quote page of a demo workspace: 404 outside a demo, and in non_saas, which sells nothing. `auth.global.ts` has
// already resolved `me`.
export default defineNuxtRouteMiddleware(() => {
  const { me } = useMe({ immediate: false })
  if (!me.value?.platform?.is_demo || me.value.commercial?.mode === 'non_saas') return abortNavigation(createError({ statusCode: 404, statusMessage: 'Not Found' }))
})
