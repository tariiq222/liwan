import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { catalogApplicationsFromSolution, enforcementRefs } from '../commercial/catalog.js'

const solution = JSON.parse(readFileSync(new URL('../../../../deploy/catalog/solutions/platform_v5.json', import.meta.url), 'utf8'))

describe('catalog enforcement references', () => {
  it('keeps the explicit entries unchanged', () => {
    expect(enforcementRefs('pmo.enabled')).toEqual(['liwan_api.requires_feature:pmo.enabled'])
    expect(enforcementRefs('projects.max_projects')).toEqual(['liwan_pmo.project_project._liwan_claim_projects'])
    expect(enforcementRefs('users.limit')).toEqual(['liwan_platform.res_users.users.limit'])
  })

  it('derives the shared feature check for an application enabled key without an entry', () => {
    expect(enforcementRefs('sales.enabled')).toEqual(['liwan_api.requires_feature:sales.enabled'])
    expect(enforcementRefs('sales.max_orders')).toEqual([])
    expect(enforcementRefs('enabled')).toEqual([])
  })

  it('applies the derivation to a new tier of the release solution', () => {
    const extended = structuredClone(solution)
    extended.tiers.push({ id: 'analytics', name: 'Analytics', modules: ['liwan_analytics'], features: ['boolean:analytics.enabled'] })
    const analytics = catalogApplicationsFromSolution(extended, 'v1').find(app => app.id === 'analytics')
    expect(analytics?.features.find(feature => feature.key === 'analytics.enabled')?.enforcement_refs)
      .toEqual(['liwan_api.requires_feature:analytics.enabled'])
  })

  it('lists the base modules plus the modules of the core tier on the core application', () => {
    const apps = catalogApplicationsFromSolution(solution, 'v1')
    const core = apps.find(app => app.id === 'core')
    expect(core?.modules).toEqual(['liwan_ai', 'liwan_api', 'liwan_chat', 'liwan_core', 'liwan_documents', 'liwan_integrations_sa', 'liwan_meetings', 'liwan_operations', 'liwan_payments', 'liwan_platform', 'liwan_tasks'])
    expect(core?.features.filter(feature => feature.kind === 'limit').map(feature => feature.key)).toContain('ai.messages.monthly')
    expect(apps.map(app => app.id)).not.toContain('assistant')
    expect(apps.find(app => app.id === 'appointments')).toMatchObject({ name_en: 'Appointments', modules: ['liwan_appointments'], sellable: true })
  })

  it('names every sold application of the release in Arabic, since the seeded bundle shows that name to the customer', () => {
    const sold = catalogApplicationsFromSolution(solution, 'v1').filter(app => app.sellable)
    expect(Object.fromEntries(sold.map(app => [app.id, app.name_ar]))).toEqual({
      crm: 'إدارة العملاء', inbox: 'رسائل العملاء', projects: 'المشاريع', people: 'الموارد البشرية', finance: 'المالية',
      appointments: 'المواعيد', sales: 'المبيعات', helpdesk: 'الدعم الفني', telephony: 'الاتصالات', inventory: 'المخزون', subscriptions: 'الاشتراكات',
    })
  })
})
