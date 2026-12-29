import { toValue, type MaybeRefOrGetter } from 'vue'
import { RAIL_PINS_COOKIE, railPinsOwner, resolveRailPins, savedRailPins, toggleRailPin, type RailPinsCookie } from './nav/railPins'

/** A cookie, read during SSR so the first paint already shows the person's own rail. */
export function useRailPins(available: MaybeRefOrGetter<string[]>) {
  const { me } = useMe()
  const cookie = useCookie<RailPinsCookie | null>(RAIL_PINS_COOKIE, { default: () => null, path: '/', sameSite: 'lax', maxAge: 60 * 60 * 24 * 365 })
  const stored = useState<RailPinsCookie | null>('rail-pins', () => cookie.value)
  const owner = computed(() => railPinsOwner(me.value?.company.id, me.value?.id))
  const saved = computed(() => savedRailPins(stored.value, owner.value))
  const hasSaved = computed(() => saved.value !== null)
  const pins = computed(() => resolveRailPins(toValue(available), saved.value, me.value?.platform?.is_demo === true))
  function replace(ids: readonly string[]) {
    if (!owner.value) return
    stored.value = { owner: owner.value, ids: resolveRailPins(toValue(available), ids) }
    cookie.value = stored.value
  }
  function toggle(id: string) {
    replace(toggleRailPin(pins.value, id))
  }
  return { pins, hasSaved, replace, toggle }
}
