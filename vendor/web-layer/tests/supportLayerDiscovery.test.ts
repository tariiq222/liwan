import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { loadNuxtConfig } from '@nuxt/kit'

const root = resolve(import.meta.dirname, '../../..')
const vendorPath = resolve(root, 'vendor/web-layer')
const load = (vendor: boolean) => loadNuxtConfig({ cwd: resolve(root, 'apps/web'), dotenv: false, overrides: vendor ? { extends: ['../../vendor/web-layer'] } : {} })

describe('explicit vendor Nuxt layer discovery', () => {
  it('adds only the explicit vendor layer and its four fail-closed private server settings', async () => {
    const customer = await load(false)
    const vendor = await load(true)
    expect(customer._layers.some(layer => layer.cwd === vendorPath)).toBe(false)
    expect(vendor._layers.some(layer => layer.cwd === vendorPath)).toBe(true)
    expect(vendor._layers.filter(layer => layer.cwd !== vendorPath).map(layer => layer.cwd)).toEqual(customer._layers.map(layer => layer.cwd))
    const expectedPrivate = {
      platformCenterControlUrl: '',
      platformServiceIssuer: '',
      platformServiceKey: '',
      platformCenterProxyUrl: '',
    }
    const privateKeys = Object.keys(expectedPrivate)
    for (const key of privateKeys) expect(Object.hasOwn(customer.runtimeConfig, key), key).toBe(false)
    const added = Object.fromEntries(Object.entries(vendor.runtimeConfig).filter(([key]) => !Object.hasOwn(customer.runtimeConfig, key)))
    expect(added).toEqual(expectedPrivate)
    const unchanged = Object.fromEntries(Object.entries(vendor.runtimeConfig).filter(([key]) => !privateKeys.includes(key)))
    expect(unchanged).toEqual(customer.runtimeConfig)
    expect(vendor.runtimeConfig.public).toEqual(customer.runtimeConfig.public)
    const publicRuntime = JSON.stringify(vendor.runtimeConfig.public)
    for (const key of privateKeys) expect(publicRuntime, key).not.toContain(key)
    expect(vendor.ignore).toContain('**/tests/**')
  })
})
