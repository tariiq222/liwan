// What the layer takes from the app it extends, as the lint sees it (`tsconfig.json` paths). The real modules rely on Nuxt
// auto-imports that exist only in a prepared app; the build and the tests resolve the real files through Nuxt's aliases.
import type { AppManifest } from '~/modules/types'

export function registerAppManifest(manifest: AppManifest): void
