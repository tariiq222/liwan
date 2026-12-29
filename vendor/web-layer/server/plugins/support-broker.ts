import { defineNitroPlugin } from 'nitropack/runtime'
import { startSupportRuntime } from '../utils/supportBroker/runtime'

export default defineNitroPlugin(async (app) => {
  const runtime = await startSupportRuntime(process.env)
  if (runtime) app.hooks.hook('close', runtime.close)
})
