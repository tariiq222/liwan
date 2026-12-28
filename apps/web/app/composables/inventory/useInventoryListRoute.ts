import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { useRouteListFilters } from '../useRouteListFilters'

/**
 * The route state of one inventory list: its filters from the route query (or, when the list is only the backdrop of an
 * action modal, from the modal's `returnTo`), the search box, `update()` for the other keys, and `location`, the address a
 * record or action modal opened from the list returns to.
 */
export function useInventoryListRoute(listPath: string, background: () => boolean | undefined) {
  const route = useRoute()
  const router = useRouter()
  const returnTo = (value: unknown, fallback: string) => safeReturnTo(value, fallback, [listPath])
  const filters = useRouteListFilters({ background, fallbackPath: () => listPath, safeReturnTo: returnTo })
  const location = computed(() => background() && typeof route.query.returnTo === 'string'
    ? returnTo(route.query.returnTo, listPath)
    : router.resolve({ path: listPath, query: route.query }).fullPath)
  return { ...filters, location }
}

/** The action modal's address back to its list: the `returnTo` it was opened with, else the list itself. */
export function useActionModalBack(listPath: string) {
  const route = useRoute()
  return computed(() => safeReturnTo(route.query.returnTo, listPath, [listPath]))
}
