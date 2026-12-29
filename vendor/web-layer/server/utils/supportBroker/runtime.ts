import { SupportBroker } from './broker'
import { listenSupportSocket } from './socket'
import { makeSupportTransport, trustedOrigin } from './transport'

export type SupportRuntime = { broker: SupportBroker; browserOrigin: string; close: () => Promise<void> }
let runtime: SupportRuntime | null = null
export function currentSupportRuntime(): SupportRuntime | null { return runtime }

/** Read server process environment only; none of these values belongs to Nuxt public runtime config. */
export async function startSupportRuntime(env: NodeJS.ProcessEnv): Promise<SupportRuntime | null> {
  if (env.LIWAN_SUPPORT_BROKER_ENABLED !== '1' || env.LIWAN_SUPPORT_BROKER_COMMERCIAL_MODE !== 'saas') return null
  if (runtime) throw new Error('support_broker_already_started')
  let config: { socket: string; origin: string; transport: ReturnType<typeof makeSupportTransport> }
  try {
    if (!env.LIWAN_SUPPORT_BROKER_SOCKET_PATH || !env.LIWAN_SUPPORT_BROKER_BROWSER_ORIGIN) return null
    config = {
      socket: env.LIWAN_SUPPORT_BROKER_SOCKET_PATH,
      origin: trustedOrigin(env.LIWAN_SUPPORT_BROKER_BROWSER_ORIGIN).origin,
      transport: makeSupportTransport({
        vendorSourceUrl: env.LIWAN_SUPPORT_BROKER_VENDOR_SOURCE_URL ?? '', controlUrl: env.NUXT_PLATFORM_CENTER_CONTROL_URL ?? '',
        issuer: env.NUXT_PLATFORM_SERVICE_ISSUER ?? '', key: env.NUXT_PLATFORM_SERVICE_KEY ?? '',
        sourceMode: (env.LIWAN_SUPPORT_BROKER_SOURCE_MODE ?? 'guarded') as 'guarded' | 'dedicated', proxyUrl: env.NUXT_PLATFORM_CENTER_PROXY_URL,
      }),
    }
  } catch { return null }
  const broker = new SupportBroker({ issuer: env.NUXT_PLATFORM_SERVICE_ISSUER!, ...config.transport })
  const socket = await listenSupportSocket(config.socket, broker)
  const active: SupportRuntime = { broker, browserOrigin: config.origin, close: async () => {
    if (runtime === active) runtime = null
    await socket.close()
  } }
  runtime = active
  return active
}
