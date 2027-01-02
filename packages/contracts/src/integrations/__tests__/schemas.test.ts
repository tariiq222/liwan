import { describe, expect, it } from 'vitest'
import {
  IntegrationConnectionCreateSchema,
  IntegrationConnectionListSchema,
  IntegrationConnectionSchema,
  IntegrationConnectionUpdateSchema,
  IntegrationKeySchema,
  IntegrationKeyWithValueSchema,
  IntegrationOAuthStartResponseSchema,
  IntegrationOAuthStartSchema,
  IntegrationProviderCapabilitySchema,
  IntegrationProviderListSchema,
  IntegrationProviderSchema,
  IntegrationSecretRotationSchema,
  IntegrationStateSchema,
} from '../index'

const PROVIDER = {
  code: 'meta', auth: 'keys', secrets: ['access_token', 'app_secret'], generated_secrets: ['verify_token'], attributes: ['app_id'],
  uses: [{ key: 'inbox.whatsapp', owner: 'liwan_inbox' }], settings_path: null, oauth_ready: null, capabilities: [], sender_kinds: {},
}
const CONNECTION = {
  ref: 'connection:3', id: 3, provider: 'meta', auth: 'keys', external_id: '1029384756', label: 'متجر الورد',
  app_id: '555', state: 'connected', status_message: '', last_checked: '2030-01-15T10:30:00Z', token_expires_at: null,
  secrets: [{ name: 'access_token', present: true }, { name: 'verify_token', present: true }],
  used_by: ['inbox.whatsapp'],
  webhooks: [{ use: 'inbox.whatsapp', url: 'https://app.example/api/v1/inbox/hooks/whatsapp' }],
  settings_path: null,
}
const EXTERNAL = {
  ...CONNECTION, ref: 'external:zatca', id: null, provider: 'zatca', auth: 'external', external_id: null, label: '', app_id: null,
  state: 'not_configured', last_checked: null, secrets: [], used_by: [], webhooks: [], settings_path: '/settings/apps/finance#zatca',
}

describe('IntegrationProviderSchema', () => {
  it('accepts the registry shape and lists it with a total', () => {
    expect(IntegrationProviderSchema.parse(PROVIDER)).toEqual(PROVIDER)
    expect(IntegrationProviderListSchema.parse({ items: [PROVIDER], total: 1 }).total).toBe(1)
  })

  it('carries oauth readiness as a boolean for oauth providers and null otherwise', () => {
    const oauth = { ...PROVIDER, code: 'tiktok', auth: 'oauth' }
    expect(IntegrationProviderSchema.parse({ ...oauth, oauth_ready: true }).oauth_ready).toBe(true)
    expect(IntegrationProviderSchema.parse({ ...oauth, oauth_ready: false }).oauth_ready).toBe(false)
    expect(() => IntegrationProviderSchema.parse({ ...PROVIDER, oauth_ready: undefined })).toThrow()
  })

  it('carries the declared capabilities from the registry and rejects an unknown one', () => {
    expect(IntegrationProviderCapabilitySchema.options).toEqual([
      'messaging.send', 'messaging.templates', 'messaging.status', 'senders.list', 'voice.call', 'voice.status', 'lookup', 'human_check',
    ])
    const twilioCaps = ['senders.list', 'messaging.send', 'messaging.templates', 'messaging.status', 'voice.call', 'voice.status', 'lookup']
    expect(IntegrationProviderSchema.parse({ ...PROVIDER, code: 'twilio', capabilities: twilioCaps }).capabilities).toEqual(twilioCaps)
    expect(IntegrationProviderSchema.parse({ ...PROVIDER, code: 'unifonic', capabilities: ['messaging.send'] }).capabilities).toEqual(['messaging.send'])
    expect(() => IntegrationProviderSchema.parse({ ...PROVIDER, capabilities: ['fax.send'] })).toThrow()
    expect(() => IntegrationProviderSchema.parse({ ...PROVIDER, capabilities: undefined })).toThrow()
  })

  it('names the sender kinds of each channel and rejects an unknown channel, kind or an empty list', () => {
    const kinds = { sms: ['alphanumeric'] }
    expect(IntegrationProviderSchema.parse({ ...PROVIDER, code: 'unifonic', sender_kinds: kinds }).sender_kinds).toEqual(kinds)
    expect(() => IntegrationProviderSchema.parse({ ...PROVIDER, sender_kinds: { fax: ['number'] } })).toThrow()
    expect(() => IntegrationProviderSchema.parse({ ...PROVIDER, sender_kinds: { sms: ['pigeon'] } })).toThrow()
    expect(() => IntegrationProviderSchema.parse({ ...PROVIDER, sender_kinds: { sms: [] } })).toThrow()
    expect(() => IntegrationProviderSchema.parse({ ...PROVIDER, sender_kinds: undefined })).toThrow()
  })

  it('is strict and rejects an unknown auth type or a relative settings path', () => {
    expect(() => IntegrationProviderSchema.parse({ ...PROVIDER, token: 'x' })).toThrow()
    expect(() => IntegrationProviderSchema.parse({ ...PROVIDER, auth: 'basic' })).toThrow()
    expect(() => IntegrationProviderSchema.parse({ ...PROVIDER, settings_path: 'settings' })).toThrow()
    expect(() => IntegrationProviderListSchema.parse({ items: [PROVIDER], total: -1 })).toThrow()
  })
})

describe('IntegrationKeySchema', () => {
  const KEY = {
    id: 8, company_id: 1, name: 'Control plane', prefix: 'AAAAAAAAAAAA', scopes: ['subscriptions.read'], bound_record: null,
    customer: null, rate_limit_per_minute: 60, active: true, created_at: '2026-12-21T09:00:00Z', last_used_at: null, rotated_at: null,
  }

  it('a key has no kind and no origins; a liwan_pk_ value is refused', () => {
    expect(IntegrationKeySchema.parse(KEY)).toEqual(KEY)
    expect(IntegrationKeySchema.safeParse({ ...KEY, kind: 'secret' }).success).toBe(false)
    expect(IntegrationKeySchema.safeParse({ ...KEY, allowed_origins: null }).success).toBe(false)
    expect(IntegrationKeyWithValueSchema.safeParse({ key: KEY, value: `liwan_sk_${'A'.repeat(43)}` }).success).toBe(true)
    expect(IntegrationKeyWithValueSchema.safeParse({ key: KEY, value: `liwan_pk_${'A'.repeat(43)}` }).success).toBe(false)
  })
})

describe('IntegrationConnectionSchema', () => {
  it('accepts a stored connection and an external one without an id', () => {
    expect(IntegrationConnectionSchema.parse(CONNECTION)).toEqual(CONNECTION)
    expect(IntegrationConnectionSchema.parse(EXTERNAL).id).toBeNull()
  })

  it('is strict: it exposes secret presence and never a value', () => {
    expect(() => IntegrationConnectionSchema.parse({ ...CONNECTION, access_token: 'x' })).toThrow()
    expect(() => IntegrationConnectionSchema.parse({ ...CONNECTION, secrets: [{ name: 'access_token', present: true, value: 'x' }] })).toThrow()
  })

  it('knows exactly the five states', () => {
    expect(IntegrationStateSchema.options).toEqual(['not_configured', 'pending', 'connected', 'error', 'disabled'])
    expect(() => IntegrationConnectionSchema.parse({ ...CONNECTION, state: 'ok' })).toThrow()
  })

  it('rejects a non-positive id, an empty ref and a malformed webhook address', () => {
    expect(() => IntegrationConnectionSchema.parse({ ...CONNECTION, id: 0 })).toThrow()
    expect(() => IntegrationConnectionSchema.parse({ ...CONNECTION, ref: '' })).toThrow()
    expect(() => IntegrationConnectionSchema.parse({ ...CONNECTION, webhooks: [{ use: 'inbox.whatsapp', url: 'not a url' }] })).toThrow()
  })

  it('wraps connections with a total and rejects extra keys', () => {
    expect(IntegrationConnectionListSchema.parse({ items: [CONNECTION, EXTERNAL], total: 2 }).items).toHaveLength(2)
    expect(() => IntegrationConnectionListSchema.parse({ items: [], total: 0, next: 2 })).toThrow()
  })
})

describe('IntegrationConnectionCreateSchema', () => {
  const body = { provider: 'meta', external_id: ' 1029384756 ', secrets: { access_token: ' token-1234 ' } }

  it('trims what the customer typed and keeps the optional fields optional', () => {
    expect(IntegrationConnectionCreateSchema.parse(body)).toEqual({ provider: 'meta', external_id: '1029384756', secrets: { access_token: 'token-1234' } })
    expect(IntegrationConnectionCreateSchema.parse({ ...body, label: 'x', app_id: '5' }).app_id).toBe('5')
  })

  it('refuses an empty account id, no secret, a blank secret and unknown keys', () => {
    expect(() => IntegrationConnectionCreateSchema.parse({ ...body, external_id: ' ' })).toThrow()
    expect(() => IntegrationConnectionCreateSchema.parse({ ...body, secrets: {} })).toThrow()
    expect(() => IntegrationConnectionCreateSchema.parse({ ...body, secrets: { access_token: ' ' } })).toThrow()
    expect(() => IntegrationConnectionCreateSchema.parse({ ...body, secrets: { access_token: 'short' } })).toThrow()
    expect(() => IntegrationConnectionCreateSchema.parse({ ...body, external_id: '1'.repeat(65) })).toThrow()
    expect(() => IntegrationConnectionCreateSchema.parse({ ...body, state: 'connected' })).toThrow()
  })
})

describe('IntegrationConnectionUpdateSchema', () => {
  it('clears an optional app id explicitly while rejecting a blank string', () => {
    expect(IntegrationConnectionUpdateSchema.parse({ app_id: null })).toEqual({ app_id: null })
    expect(() => IntegrationConnectionUpdateSchema.parse({ app_id: ' ' })).toThrow()
  })

  it('accepts a label, secrets or the two allowed states', () => {
    expect(IntegrationConnectionUpdateSchema.parse({ state: 'disabled' }).state).toBe('disabled')
    expect(IntegrationConnectionUpdateSchema.parse({ state: 'pending' }).state).toBe('pending')
    expect(IntegrationConnectionUpdateSchema.parse({ secrets: { app_secret: 'secret-12' } }).secrets).toEqual({ app_secret: 'secret-12' })
  })

  it('refuses an empty body, a state the customer cannot set and unknown keys', () => {
    expect(() => IntegrationConnectionUpdateSchema.parse({})).toThrow()
    expect(() => IntegrationConnectionUpdateSchema.parse({ state: 'connected' })).toThrow()
    expect(() => IntegrationConnectionUpdateSchema.parse({ provider: 'tiktok' })).toThrow()
  })
})

describe('OAuth and rotation', () => {
  it('starts with at least one use and nothing else', () => {
    expect(IntegrationOAuthStartSchema.parse({ uses: ['inbox.tiktok'] }).uses).toEqual(['inbox.tiktok'])
    expect(() => IntegrationOAuthStartSchema.parse({ uses: [] })).toThrow()
    expect(() => IntegrationOAuthStartSchema.parse({ uses: ['inbox.tiktok'], connection_id: 4 })).toThrow()
  })

  it('answers with an https authorize address only', () => {
    expect(IntegrationOAuthStartResponseSchema.parse({ authorize_url: 'https://www.tiktok.com/v2/auth/authorize/' }).authorize_url).toContain('https://')
    expect(() => IntegrationOAuthStartResponseSchema.parse({ authorize_url: 'http://www.tiktok.com/auth' })).toThrow()
    expect(() => IntegrationOAuthStartResponseSchema.parse({ authorize_url: 'javascript:alert(1)' })).toThrow()
  })

  it('shows a rotated secret as a name and a value', () => {
    expect(IntegrationSecretRotationSchema.parse({ name: 'verify_token', value: 'abc' })).toEqual({ name: 'verify_token', value: 'abc' })
    expect(() => IntegrationSecretRotationSchema.parse({ name: 'verify_token', value: '' })).toThrow()
  })
})
