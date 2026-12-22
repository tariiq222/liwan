import { defineNuxtPlugin } from 'nuxt/app'
import { registerAppManifest } from '~/modules/manifests'
import manifest from '../modules/platform-center/manifest'

// Runs before the shell reads the manifests; registering is idempotent, so the server may run it on every request.
export default defineNuxtPlugin(() => {
  registerAppManifest(manifest)
})
