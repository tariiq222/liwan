import type { PlatformRoute } from '../../routes.js'

// Kept apart from the fixtures: `vi.mock` loads it while `routes.ts` is still being replaced, so it must import nothing that imports `routes.ts`.
/** Mounts the routes under test in place of the mounted routes of the same name (tests inject their own sources and clock). */
export function withRoutes<M extends { PLATFORM_ROUTES: readonly PlatformRoute[] }>(real: M, routes: readonly PlatformRoute[]): M {
  const replaced = new Set(routes.map(route => route.name))
  return { ...real, PLATFORM_ROUTES: [...real.PLATFORM_ROUTES.filter(route => !replaced.has(route.name)), ...routes] }
}
