import { describe, expect, it } from 'vitest'
import { FINANCE_MODULE_KEYS } from '@liwan/contracts'
import manifest from '../manifest'
import { canReach, canReachPath, disabledSectionForPath, planDenialCode } from '../../../utils/accessPolicy'
import { contextLinksForModule, useNav, visibleSettingsPages } from '../../../composables/nav/shellModules'
import { visibleCommands } from '../../../composables/nav/paletteModel'
import { sectionOpen } from '../../registry'

const CAPABILITIES = [
  'finance.invoices.read', 'finance.invoices.post', 'finance.entries.read', 'finance.entries.manage', 'finance.entries.post',
  'finance.payments.read', 'finance.payments.manage', 'finance.budgets.read', 'finance.budgets.manage', 'finance.assets.read', 'finance.assets.manage',
  'finance.analytic.read', 'finance.analytic.manage', 'finance.setup.read', 'finance.setup.manage', 'finance.statements.read',
  'finance.currency.read', 'finance.currency.manage', 'finance.entries.read',
]
const identity = (opts: { entitled: boolean; sections?: Record<string, boolean> }) => ({
  capabilities: CAPABILITIES,
  entitlements: { 'finance.enabled': opts.entitled },
  ...(opts.sections ? { sections: opts.sections } : {}),
})
const sectionsWith = (off: string[]) => Object.fromEntries(FINANCE_MODULE_KEYS.map(key => [`finance.${key}`, !off.includes(key)]))

const GATED: Array<[string, string, string]> = [
  ['budgets', '/finance/budgets', 'finance.budgets.read'],
  ['budgets', '/finance/budgets/new', 'finance.budgets.manage'],
  ['budgets', '/finance/reports/budget-vs-actual', 'finance.budgets.read'],
  ['assets', '/finance/assets', 'finance.assets.read'],
  ['assets', '/finance/assets/new', 'finance.assets.manage'],
  ['assets', '/finance/assets/2/correct', 'finance.assets.manage'],
  ['assets', '/settings/apps/finance/asset-profiles', 'finance.assets.read'],
  ['assets', '/settings/apps/finance/asset-profiles/new', 'finance.assets.manage'],
  ['analytic', '/finance/reports/analytic', 'finance.analytic.read'],
  ['analytic', '/settings/apps/finance/analytic-plans/new', 'finance.analytic.manage'],
  ['cheques', '/finance/cheques', 'finance.payments.read'],
  ['cheques', '/finance/cheques/new', 'finance.payments.manage'],
  ['cheques', '/finance/cheques/deposits/new', 'finance.payments.manage'],
  ['recurring', '/finance/accounting/templates', 'finance.entries.read'],
  ['recurring', '/finance/accounting/templates/new', 'finance.entries.manage'],
  ['recurring', '/finance/accounting/templates/4/edit', 'finance.entries.manage'],
  ['recurring', '/finance/accounting/templates/4/entries/new', 'finance.entries.manage'],
  ['recurring', '/finance/accounting/entries/7/schedule', 'finance.entries.post'],
  ['recurring', '/finance/sales/invoices/7/schedule', 'finance.invoices.post'],
  ['recurring', '/finance/purchases/bills/7/schedule', 'finance.invoices.post'],
  ['multi_currency', '/finance/accounting/fx-revaluations', 'finance.currency.read'],
  ['multi_currency', '/finance/accounting/fx-revaluations/new', 'finance.currency.manage'],
  ['multi_currency', '/finance/accounting/fx-revaluations/3', 'finance.currency.read'],
  ['multi_currency', '/settings/apps/finance/currencies', 'finance.currency.read'],
  ['multi_currency', '/settings/apps/finance/currencies/USD', 'finance.currency.read'],
  ['multi_currency', '/settings/apps/finance/currencies/USD/rates/new', 'finance.currency.manage'],
  ['multi_currency', '/settings/apps/finance/currencies/USD/rates/4/edit', 'finance.currency.manage'],
]

describe('finance optional sections: entitlement and switch together', () => {
  it('declares one section per switch it has screens for, each pointing at the settings card', () => {
    expect(manifest.sections?.map(section => section.key)).toEqual(['finance.budgets', 'finance.assets', 'finance.analytic', 'finance.cheques', 'finance.recurring', 'finance.multi_currency'])
    for (const section of manifest.sections ?? []) {
      expect(FINANCE_MODULE_KEYS).toContain(section.key.replace('finance.', ''))
      expect(section.settingsTo).toBe('/settings/apps/finance#modules')
    }
    const named = (manifest.routeCapabilities ?? []).flatMap(rule => (rule.section ? [rule.section] : []))
    expect(new Set(named)).toEqual(new Set(manifest.sections?.map(section => section.key)))
  })

  it('treats a section nobody published as open and only an explicit off as closed', () => {
    expect(sectionOpen(identity({ entitled: true }), 'finance.assets')).toBe(true)
    expect(sectionOpen(identity({ entitled: true, sections: { 'finance.assets': true } }), 'finance.assets')).toBe(true)
    expect(sectionOpen(identity({ entitled: true, sections: { 'finance.assets': false } }), 'finance.assets')).toBe(false)
    expect(sectionOpen(null, 'finance.assets')).toBe(true)
    expect(sectionOpen(identity({ entitled: true }), null)).toBe(true)
  })

  describe.each([[true, true], [true, false], [false, true], [false, false]])('entitled=%s switched on=%s', (entitled, on) => {
    const me = identity({ entitled, sections: sectionsWith(on ? [] : ['budgets', 'assets', 'analytic', 'cheques', 'recurring', 'multi_currency']) })
    const open = entitled && on

    it.each(GATED)('%s: %s', (_section, path, capability) => {
      expect(canReach(me, capability, path)).toBe(open)
      expect(canReachPath(me, path)).toBe(open)
    })

    it('leaves the sections that have no switch to the entitlement alone', () => {
      expect(canReachPath(me, '/finance/reports/trial-balance')).toBe(entitled)
    })
  })

  it('names the cause: the plan first, then the company switch', () => {
    const off = sectionsWith(['assets'])
    expect(planDenialCode(identity({ entitled: true, sections: off }), '/finance/assets')).toBe('section_disabled')
    expect(planDenialCode(identity({ entitled: false, sections: off }), '/finance/assets')).toBe('feature_not_included')
    expect(planDenialCode(identity({ entitled: true, sections: off }), '/finance/budgets')).toBeNull()
    expect(disabledSectionForPath(identity({ entitled: true, sections: off }), '/finance/assets/new')?.key).toBe('finance.assets')
    expect(disabledSectionForPath(identity({ entitled: true, sections: off }), '/finance/budgets')).toBeNull()
  })

  it('allows an asset reader to open the record but not its correction page', () => {
    const me = { ...identity({ entitled: true }), capabilities: ['finance.assets.read'] }
    expect(canReachPath(me, '/finance/assets/2')).toBe(true)
    expect(canReachPath(me, '/finance/assets/2/correct')).toBe(false)
  })

  it('removes a switched-off section from the nav, the sidebar, the create button and the palette', () => {
    const on = identity({ entitled: true, sections: sectionsWith([]) })
    const off = identity({ entitled: true, sections: sectionsWith(['budgets', 'assets', 'recurring']) })
    const navTargets = (me: typeof on) => useNav(me).map(item => item.to)
    expect(navTargets(on)).toEqual(expect.arrayContaining(['/finance/budgets', '/finance/assets']))
    expect(navTargets(off)).not.toContain('/finance/budgets')
    expect(navTargets(off)).not.toContain('/finance/assets')
    expect(navTargets(off)).toContain('/finance/sales/invoices')

    const links = (me: typeof on, path: string) => contextLinksForModule('finance', me, path).map(link => link.id)
    expect(links(on, '/finance/assets')).toEqual(expect.arrayContaining(['new-asset', 'finance-assets', 'finance-budgets']))
    expect(links(off, '/finance/assets')).not.toEqual(expect.arrayContaining(['new-asset']))
    expect(links(off, '/finance/assets')).not.toContain('finance-assets')
    expect(links(off, '/finance/assets')).not.toContain('finance-budgets')
    expect(links(off, '/finance/assets')).toContain('finance-reports')
    expect(links(on, '/finance/accounting/entries')).toContain('accounting-templates')
    expect(links(off, '/finance/accounting/entries')).not.toContain('accounting-templates')

    const commands = (me: typeof on) => visibleCommands(me).map(command => command.id)
    expect(commands(on)).toEqual(expect.arrayContaining(['finance.new-budget', 'finance.new-asset', 'finance.new-entry-template']))
    expect(commands(off)).not.toContain('finance.new-budget')
    expect(commands(off)).not.toContain('finance.new-asset')
    expect(commands(off)).not.toContain('finance.new-entry-template')
  })

  it('lists the analytic card and the asset-profile page in settings only while their section is on', () => {
    const parts = (me: ReturnType<typeof identity>) => visibleSettingsPages(me).find(({ page }) => page.id === 'finance')?.parts.map(part => part.id) ?? []
    expect(parts(identity({ entitled: true, sections: sectionsWith([]) }))).toEqual(expect.arrayContaining(['analytic', 'asset-profiles', 'modules']))
    const off = parts(identity({ entitled: true, sections: sectionsWith(['analytic', 'assets']) }))
    expect(off).not.toContain('analytic')
    expect(off).not.toContain('asset-profiles')
    expect(parts(identity({ entitled: true, sections: sectionsWith([]) }))).toEqual(expect.arrayContaining(['currency', 'currencies']))
    const currencyOff = parts(identity({ entitled: true, sections: sectionsWith(['multi_currency']) }))
    expect(currencyOff).not.toContain('currency')
    expect(currencyOff).not.toContain('currencies')
    // The switches themselves stay reachable: that is where the section is turned back on.
    expect(off).toEqual(expect.arrayContaining(['modules', 'presets']))
  })
})
