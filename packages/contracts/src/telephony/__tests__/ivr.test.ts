import { describe, expect, it } from 'vitest'
import { TelephonyIvrConfigSchema, TelephonyIvrSchema, TelephonyPromptUploadSchema } from '../ivr'
const menu = { key: 'sales', name: 'Sales', promptId: 1, timeoutSeconds: 5, attempts: 2, options: [{ digit: '1', destination: { type: 'queue', queueId: 1 } }], fallback: { type: 'hangup' } }
describe('visual IVR contracts', () => {
  it('accepts an empty, inactive configuration', () => {
    const config = { menus: [], bindings: [], closedPromptId: null }
    expect(TelephonyIvrSchema.parse({ revision: 0, draft: config, active: config, pending: false }).revision).toBe(0)
  })
  it('rejects duplicate keys, digits and missing menu bindings', () => {
    expect(TelephonyIvrConfigSchema.safeParse({ menus: [menu, menu], bindings: [], closedPromptId: null }).success).toBe(false)
    expect(TelephonyIvrConfigSchema.safeParse({ menus: [{ ...menu, options: [menu.options[0], menu.options[0]] }], bindings: [], closedPromptId: null }).success).toBe(false)
    expect(TelephonyIvrConfigSchema.safeParse({ menus: [], bindings: [{ lineId: 1, number: '+966111111111', menuKey: 'missing' }], closedPromptId: null }).success).toBe(false)
  })
  it('requires internal destinations, bounded attempts and trimmed prompt names', () => {
    expect(TelephonyIvrConfigSchema.safeParse({ menus: [{ ...menu, attempts: 4 }], bindings: [], closedPromptId: null }).success).toBe(false)
    expect(TelephonyPromptUploadSchema.parse({ name: '  Welcome  ', filename: 'welcome.wav', contentBase64: 'AA==' }).name).toBe('Welcome')
  })
})
