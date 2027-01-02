import { describe, expect, it } from 'vitest'
import * as model from '../personalModel'
import { withManifests } from '../../../modules/manifests'
import { activeShellModule } from '../activeRoute'
import type { AppManifest } from '../../../modules/types'

const identity = (caps: string[], features = ['desk.enabled', 'desk.pay']) => ({
  capabilities: caps, platform: { readable_features: features, writable_features: features },
})
const desk: AppManifest = {
  id: 'desk', feature: 'desk.enabled', routePrefixes: ['/desk', '/account/leave', '/account/pay'],
  rail: [{ id: 'desk', labelKey: 'desk.title', icon: 'i-lucide-inbox', to: '/desk', order: 10 }], nav: [],
  routeCapabilities: [
    { pattern: /^\/account\/leave/, capability: 'desk.leave.read' },
    { pattern: /^\/account\/pay/, capability: 'desk.employee.read', feature: 'desk.pay' },
  ],
  personal: [
    { id: 'desk-pay', section: 'pay', servedFromHomeCompany: true, labelKey: 'desk.pay', descriptionKey: 'desk.payDesc', icon: 'i-lucide-receipt', to: '/account/pay', capability: 'desk.employee.read', feature: 'desk.pay' },
    { id: 'desk-leave', section: 'leave', servedFromHomeCompany: true, labelKey: 'desk.leave', descriptionKey: 'desk.leaveDesc', icon: 'i-lucide-calendar', to: '/account/leave', capability: 'desk.leave.read' },
  ],
}

describe('personal employee destinations', () => {
  it('keeps the demo account sidebar free of blocked identity settings links', () => {
    const demo = { ...identity([]), platform: { ...identity([]).platform, is_demo: true } }
    const paths = model.personalContextLinks(demo).map(link => link.to)
    expect(paths).toContain('/account')
    expect(paths).not.toContain('/account/settings')
  })

  it('keeps application-owned personal routes outside the application rail selection', () => {
    withManifests([desk], () => {
      expect(activeShellModule('/account/leave')).toBeNull()
      expect(activeShellModule('/ACCOUNT/leave?scope=mine')).toBeNull()
    })
  })

  it('provides a permission-filtered personal destination model', () => {
    expect(model).toHaveProperty('personalEntries', expect.any(Function))
  })

  it('uses a stable personal order rather than application declaration order', () => {
    withManifests([desk], () => {
      expect(model.personalEntries(identity(['desk.leave.read', 'desk.employee.read'])).map(entry => entry.section)).toEqual(['leave', 'pay'])
    })
  })

  it('orders everyday services ahead of occasional read-only profile records while keeping the profile record first', () => {
    const full: AppManifest = {
      id: 'desk',
      feature: 'desk.enabled',
      routePrefixes: ['/desk', '/account'],
      rail: [{ id: 'desk', labelKey: 'desk.title', icon: 'i-lucide-inbox', to: '/desk', order: 10 }],
      nav: [],
      routeCapabilities: [{ pattern: /^\/account\//, capability: 'desk.read' }],
      personal: [
        { id: 'warnings', section: 'profile', labelKey: 'k', descriptionKey: 'd', icon: 'i-lucide-circle', to: '/account/warnings', capability: 'desk.read' },
        { id: 'onboarding', section: 'profile', labelKey: 'k', descriptionKey: 'd', icon: 'i-lucide-circle', to: '/account/onboarding', capability: 'desk.read' },
        { id: 'documents', section: 'documents', labelKey: 'k', descriptionKey: 'd', icon: 'i-lucide-circle', to: '/account/documents', capability: 'desk.read' },
        { id: 'assets', section: 'assets', labelKey: 'k', descriptionKey: 'd', icon: 'i-lucide-circle', to: '/account/assets', capability: 'desk.read' },
        { id: 'insurance', section: 'profile', labelKey: 'k', descriptionKey: 'd', icon: 'i-lucide-circle', to: '/account/insurance', capability: 'desk.read' },
        { id: 'pay', section: 'pay', labelKey: 'k', descriptionKey: 'd', icon: 'i-lucide-circle', to: '/account/pay', capability: 'desk.read' },
        { id: 'schedule', section: 'schedule', labelKey: 'k', descriptionKey: 'd', icon: 'i-lucide-circle', to: '/account/schedule', capability: 'desk.read' },
        { id: 'requests', section: 'requests', labelKey: 'k', descriptionKey: 'd', icon: 'i-lucide-circle', to: '/account/requests', capability: 'desk.read' },
        { id: 'leave', section: 'leave', labelKey: 'k', descriptionKey: 'd', icon: 'i-lucide-circle', to: '/account/leave', capability: 'desk.read' },
        { id: 'profile', section: 'profile', labelKey: 'k', descriptionKey: 'd', icon: 'i-lucide-circle', to: '/account/profile', capability: 'desk.read' },
      ],
    }
    withManifests([full], () => {
      expect(model.personalEntries(identity(['desk.read'])).map(entry => entry.id)).toEqual([
        'profile', 'leave', 'requests', 'schedule', 'pay', 'insurance', 'assets', 'documents', 'onboarding', 'warnings',
      ])
    })
  })

  it('hides missing capabilities, features and explicit additional capabilities', () => {
    withManifests([desk], () => {
      expect(model.personalEntries(identity(['desk.employee.read'], ['desk.enabled']))).toEqual([])
      expect(model.personalEntries(identity(['desk.leave.read'], []))).toEqual([])
      expect(model.personalEntries(undefined)).toEqual([])
    })
    withManifests([{ ...desk, personal: [{ ...desk.personal![0]!, requiredCapabilities: ['desk.documents.read'] }] }], () => {
      expect(model.personalEntries(identity(['desk.employee.read']))).toEqual([])
      expect(model.personalEntries(identity(['desk.employee.read', 'desk.documents.read']))).toHaveLength(1)
    })
  })

  it('does not leak registry section identifiers into visible sidebar headings', () => {
    withManifests([desk], () => {
      const links = model.personalContextLinks(identity(['desk.leave.read', 'desk.employee.read']))
      expect(links.every(link => !link.section)).toBe(true)
    })
  })

  it('checks the target route in addition to a contribution capability', () => {
    withManifests([{ ...desk, personal: [{ ...desk.personal![1]!, capability: 'desk.employee.read' }] }], () => {
      expect(model.personalEntries(identity(['desk.employee.read']))).toEqual([])
    })
  })
})

describe('personal entries after a switch to another company', () => {
  it('follow the capabilities of the home company, not those of the working company', () => {
    withManifests([desk], () => {
      const switched = { ...identity(['liwan.reader']), home_capabilities: ['desk.leave.read', 'desk.employee.read'] }
      expect(model.personalEntries(switched).map(entry => entry.section)).toEqual(['leave', 'pay'])
      expect(model.personalContextLinks(switched).map(link => link.id)).toEqual(['personal-overview', 'personal-leave', 'personal-pay', 'personal-settings'])
      const homeEmpty = { ...identity(['desk.leave.read', 'desk.employee.read']), home_capabilities: ['liwan.reader'] }
      expect(model.personalEntries(homeEmpty)).toEqual([])
    })
  })
})

describe('a personal entry that is not served from the home company', () => {
  const requests: AppManifest = {
    id: 'desk', feature: 'desk.enabled', routePrefixes: ['/desk', '/account/requests'],
    rail: [{ id: 'desk', labelKey: 'desk.title', icon: 'i-lucide-inbox', to: '/desk', order: 10 }], nav: [],
    routeCapabilities: [{ pattern: /^\/account\/requests/, capability: 'desk.requests.read' }],
    personal: [{ id: 'desk-requests', section: 'requests', labelKey: 'desk.requests', descriptionKey: 'desk.requestsDesc', icon: 'i-lucide-files', to: '/account/requests', capability: 'desk.requests.read' }],
  }
  it('follows the working company, whatever the home company holds', () => {
    withManifests([requests], () => {
      expect(model.personalEntries({ ...identity(['desk.requests.read']), home_capabilities: [] }).map(entry => entry.section)).toEqual(['requests'])
      expect(model.personalEntries({ ...identity([]), home_capabilities: ['desk.requests.read'] })).toEqual([])
    })
  })
})
