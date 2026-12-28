import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { loadNuxtConfig } from '@nuxt/kit'

const root = resolve(import.meta.dirname, '../../..')
const vendorPath = resolve(root, 'vendor/web-layer')
const load = (vendor: boolean) => loadNuxtConfig({ cwd: resolve(root, 'apps/web'), dotenv: false, overrides: vendor ? { extends: ['../../vendor/web-layer'] } : {} })

describe('explicit vendor Nuxt layer discovery', () => {
  it('adds the vendor layer only to the extended build and publishes no additional runtime configuration', async () => {
    const customer = await load(false)
    const vendor = await load(true)
    expect(customer._layers.some(layer => layer.cwd === vendorPath)).toBe(false)
    expect(vendor._layers.some(layer => layer.cwd === vendorPath)).toBe(true)
    expect(vendor._layers.filter(layer => layer.cwd !== vendorPath).map(layer => layer.cwd)).toEqual(customer._layers.map(layer => layer.cwd))
    expect(vendor.runtimeConfig).toEqual(customer.runtimeConfig)
    expect(vendor.ignore).toContain('**/tests/**')
  })
})
