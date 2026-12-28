/** The layer's server-only runtime config (`NUXT_PLATFORM_CENTER_CONTROL_URL`, `NUXT_PLATFORM_SERVICE_ISSUER`, `NUXT_PLATFORM_SERVICE_KEY`, `NUXT_PLATFORM_CENTER_PROXY_URL`) and the app's own `odooUrl`. */
export type PlatformCenterRuntimeConfig = {
  platformCenterControlUrl?: string
  platformServiceIssuer?: string
  platformServiceKey?: string
  platformCenterProxyUrl?: string
  odooUrl?: string
}

export type PlatformCenterConfig = { control: URL; issuer: string; key: string; odooUrl: string; proxyUrl?: string }

const ISSUER = /^[a-zA-Z0-9._-]{1,128}$/
const MIN_KEY_BYTES = 32
const LOOPBACK = new Set(['localhost', '127.0.0.1', '[::1]'])

/**
 * The usable configuration, or null: the centre answers 404 for an unset or unusable one, so an instance without it shows nothing
 * and never says why. The control plane is reached over https (plain http only on loopback), without credentials in the address.
 */
export function platformCenterConfig(runtime: PlatformCenterRuntimeConfig): PlatformCenterConfig | null {
  const issuer = runtime.platformServiceIssuer?.trim() ?? ''
  const key = runtime.platformServiceKey ?? ''
  if (!runtime.platformCenterControlUrl || !issuer || !key || !runtime.odooUrl) return null
  if (!ISSUER.test(issuer) || Buffer.byteLength(key) < MIN_KEY_BYTES) return null
  let control: URL
  try { control = new URL(runtime.platformCenterControlUrl) } catch { return null }
  if (control.username || control.password) return null
  const loopback = LOOPBACK.has(control.hostname)
  if (control.protocol !== 'https:' && !(control.protocol === 'http:' && loopback)) return null
  return { control, issuer, key, odooUrl: runtime.odooUrl, proxyUrl: runtime.platformCenterProxyUrl }
}
