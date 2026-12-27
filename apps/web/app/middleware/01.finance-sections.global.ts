import { useLoadFinanceSections } from '../composables/finance/useFinanceSections'

// Finance has optional sections the tenant switches on or off; the access checks read those switches from the identity,
// so they are loaded before auth.global.ts judges the route (a direct link to a switched-off section).
export default defineNuxtRouteMiddleware(async (to) => {
  if (to.meta?.access) return
  const { me, ready } = useMe()
  const load = useLoadFinanceSections()
  await ready
  if (me.value) await load(me.value)
})
