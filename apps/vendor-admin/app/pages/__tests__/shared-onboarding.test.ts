import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { sharedTenantLoginUrl, type SharedTenantProgress } from '../../composables/useSharedTenantOnboarding'

const webRoot = resolve(import.meta.dirname, '../../..')
const form = readFileSync(resolve(webRoot, 'app/pages/customers/new.vue'), 'utf8')
const detail = ['app/components/vendor/WorkspacePanel.vue', 'app/composables/useWorkspaceProvisioning.ts'].map(file => readFileSync(resolve(webRoot, file), 'utf8')).join('\n')
const ready: SharedTenantProgress = { tenant_id: 'tenant', job_id: 'job', status: 'active', host: 'tenant.liwan.test', admin_login: 'admin@example.test', stage: 'active', error_code: null }

describe('shared tenant onboarding browser contract', () => {
  it('sells to a shared customer by agreement and keeps the dedicated registration', () => {
    expect(form).toContain('sharedEnabled.value ? Promise.resolve({ items: [], total: 0 })')
    // A shared customer is sold a deal, not an installed catalog version, so the versions are not read at all.
    expect(form).toContain('useVendorCatalogVersions().load(!sharedEnabled.value)')
    for (const field of ['mode', 'hosting', 'target']) expect(form).toContain(`<UFormField :label="t('vendor.tenants.fields.${field}')"`)
    expect(form).toContain("request<{ id: string }>('tenants'")
    for (const locale of ['ar', 'en']) {
      const strings = JSON.parse(readFileSync(resolve(webRoot, `i18n/locales/${locale}/vendor.json`), 'utf8')).vendor.customers.newPage
      expect(strings.noRelease).toBeTruthy(); expect(strings.noReleaseHint).toBeTruthy()
    }
  })

  it('does not publish a customer link for failed, stale, or partially activated progress', () => {
    expect(sharedTenantLoginUrl(ready)).toBe('https://tenant.liwan.test/login')
    expect(sharedTenantLoginUrl(null)).toBeNull()
    expect(sharedTenantLoginUrl({ ...ready, error_code: 'verification_failed' })).toBeNull()
    for (const status of ['registered', 'provisioning', 'needs_intervention', 'failed', 'ready']) expect(sharedTenantLoginUrl({ ...ready, status })).toBeNull()
    for (const stage of ['activating', 'verifying', 'needs_intervention', null]) expect(sharedTenantLoginUrl({ ...ready, stage })).toBeNull()
    for (const host of ['https://tenant.test', 'tenant.test/private', 'user@tenant.test', 'javascript:alert(1)', 'tenant..test']) expect(sharedTenantLoginUrl({ ...ready, host })).toBeNull()
  })

  it('localizes failure and unknown stages without displaying raw errors or private values', () => {
    expect(detail).toContain("vendor.tenants.provisioning.failed")
    expect(detail).toContain("vendor.tenants.provisioning.unavailable")
    expect(detail).toContain("? current : 'pending'")
    expect(detail).not.toContain('{{ provisioning.error_code }}')
    expect(detail).toContain('disposed = true')
    for (const lang of ['ar', 'en']) {
      const locale = JSON.parse(readFileSync(resolve(webRoot, `i18n/locales/${lang}/vendor.json`), 'utf8')).vendor.tenants.provisioning
      expect(locale.failed).toBeTruthy()
      expect(locale.stages.pending).toBeTruthy()
    }
  })
})
