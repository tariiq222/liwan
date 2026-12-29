import { defineNuxtConfig } from 'nuxt/config'

const FAMILIES = ['Workspaces', 'Operations', 'Backups', 'Health', 'Releases', 'Audit', 'Customers', 'Modules', 'Journey']

// The vendor web layer: a build that names it (`nuxt build --extends ../../vendor/web-layer`) gains the platform centre; a
// customer build never does. Nothing here is read at run time unless the first three server values below are set.
export default defineNuxtConfig({
  ignore: ['**/__tests__/**', '**/tests/**'],
  runtimeConfig: {
    // Server only. Unset: every /api/platform-center route answers 404.
    platformCenterControlUrl: '',
    platformServiceIssuer: '',
    platformServiceKey: '',
    // The way out when the control plane is on another host (deploy/stack/compose.yml). Empty: a direct call.
    platformCenterProxyUrl: '',
  },
  // Only the layer's own messages: @nuxtjs/i18n merges these files into the app's locales (names, direction and the
  // default locale belong to the app). The shell file, then one file per family of pages.
  i18n: {
    locales: ['ar', 'en'].map(code => ({ code, files: ['platformCenter', ...FAMILIES.map(family => `platformCenter${family}`)].map(name => `${code}/${name}.json`) })),
  },
  // The app's icon scan reads its own sources; the layer names the icons its manifest and pages use.
  icon: {
    clientBundle: {
      icons: ['server-cog', 'contact-round', 'headset', 'activity', 'building-2', 'workflow', 'database-backup', 'rocket', 'scroll-text'].map(name => `lucide:${name}`),
    },
  },
})
