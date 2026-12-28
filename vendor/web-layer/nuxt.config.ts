import { defineNuxtConfig } from 'nuxt/config'

// Explicit vendor-only extension (`--extends ../../vendor/web-layer`). The app supplies shared UI,
// auto-imports and authentication. Support messages are local to the page, so this minimal layer
// neither replaces global locales nor duplicates the full platform-center layer's configuration.
export default defineNuxtConfig({
  ignore: ['**/__tests__/**', '**/tests/**'],
})
