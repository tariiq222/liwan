import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { builtinRoleDescription, permissionDomainLabel } from '../labelFallback'

const app = resolve(import.meta.dirname, '../..')
const repoRoot = resolve(app, '../../..')

function catalogue(locale: 'ar' | 'en') {
  const messages = JSON.parse(readFileSync(resolve(app, `../i18n/locales/${locale}/access.json`), 'utf8'))
  const lookup = (key: string) => key.split('.').reduce<unknown>((value, part) => (value as Record<string, unknown> | undefined)?.[part], messages)
  return {
    messages,
    domains: messages.access.roles.domains as Record<string, string>,
    descriptions: messages.access.roles.descriptions as Record<string, string>,
    t: (key: string) => (typeof lookup(key) === 'string' ? lookup(key) as string : key),
    te: (key: string) => typeof lookup(key) === 'string',
  }
}

function fieldValue(recordBody: string, name: string): string {
  const match = recordBody.match(new RegExp(`<field\\b[^>]*\\bname=["']${name}["'][^>/]*>([^<]*)</field>`))
  return match ? match[1]!.trim() : ''
}

function scanOdooAccessData() {
  const addonsDir = resolve(repoRoot, 'odoo-addons')
  const roles: Array<{ key: string; nameEn: string; seed: string }> = []
  const domains = new Set<string>()
  for (const addon of readdirSync(addonsDir).sort()) {
    const dataDir = resolve(addonsDir, addon, 'data')
    if (!existsSync(dataDir)) continue
    for (const file of readdirSync(dataDir).sort()) {
      if (!file.endsWith('.xml')) continue
      const xml = readFileSync(resolve(dataDir, file), 'utf8').replace(/<!--[\s\S]*?-->/g, '')
      for (const match of xml.matchAll(/<record\b[^>]*\bmodel=["']liwan\.access\.role["'][^>/]*>([\s\S]*?)<\/record>/g)) {
        const body = match[1]!
        const key = fieldValue(body, 'key')
        if (!key) continue
        roles.push({ key, nameEn: fieldValue(body, 'name_en'), seed: fieldValue(body, 'description') })
      }
      for (const match of xml.matchAll(/<record\b[^>]*\bmodel=["']liwan\.access\.permission["'][^>/]*>([\s\S]*?)<\/record>/g)) {
        const domain = fieldValue(match[1]!, 'domain')
        if (domain) domains.add(domain)
      }
    }
  }
  return { roles, domains: [...domains].sort() }
}

const seeded = scanOdooAccessData()

describe('label fallbacks for applications that ship no label', () => {
  it('translates every seeded Odoo permission domain in both locales and humanizes unknown domains', () => {
    expect(seeded.domains.length).toBeGreaterThanOrEqual(23)
    const ar = catalogue('ar')
    const en = catalogue('en')
    expect(Object.keys(ar.domains).sort()).toEqual(Object.keys(en.domains).sort())
    for (const locale of ['ar', 'en'] as const) {
      const { domains, t, te } = catalogue(locale)
      for (const domain of seeded.domains) {
        expect(domains[domain], `${locale} missing domain ${domain}`).toBeTruthy()
        expect(permissionDomainLabel(domain, t, te), `${locale}/${domain}`).toBe(domains[domain])
      }
      expect(permissionDomainLabel('future_module', t, te)).toBe('Future module')
    }
  })

  it('routes both role screens through the fallback', () => {
    for (const file of ['components/access/roles/RolePermissionForm.vue', 'pages/settings/team/roles/new.vue']) {
      const source = readFileSync(resolve(app, file), 'utf8')
      expect(source, file).toContain('permissionDomainLabel(')
      expect(source, file).not.toContain('access.roles.domains.${')
    }
  })
})

describe('built-in role descriptions on /settings/team/roles', () => {
  it('shows the localized purpose, not the stored seed text, for every seeded built-in role', () => {
    expect(seeded.roles.length).toBeGreaterThanOrEqual(27)
    const ar = catalogue('ar')
    const en = catalogue('en')
    expect(Object.keys(ar.descriptions).sort()).toEqual(Object.keys(en.descriptions).sort())
    for (const locale of ['ar', 'en'] as const) {
      const { descriptions, t, te } = catalogue(locale)
      for (const { key, nameEn, seed } of seeded.roles) {
        const text = descriptions[key]
        expect(text, `${locale} missing description for built-in role ${key}`).toBeTruthy()
        expect(builtinRoleDescription({ type: 'built_in', key, description: seed || nameEn }, t, te), `${locale}/${key}`).toBe(text)
        if (seed) expect(text, `${locale}/${key} must not echo seed text`).not.toBe(seed)
        if (nameEn) expect(text, `${locale}/${key} must not restate English role name`).not.toBe(nameEn)
      }
    }
    for (const { key } of seeded.roles) {
      expect(ar.descriptions[key], `ar/${key} must be localized, not English`).not.toBe(en.descriptions[key])
    }
  })

  it('shows the stored description for custom roles and unknown built-ins', () => {
    for (const locale of ['ar', 'en'] as const) {
      const { t, te } = catalogue(locale)
      expect(builtinRoleDescription({ type: 'custom', key: 'custom_x', description: 'Private role' }, t, te)).toBe('Private role')
      expect(builtinRoleDescription({ type: 'built_in', key: 'future_role', description: 'Future seed text' }, t, te)).toBe('Future seed text')
    }
  })

  it('routes the role table and the readonly role form through the localized description', () => {
    const table = readFileSync(resolve(app, 'components/access/roles/RoleTable.vue'), 'utf8')
    expect(table).toContain('builtinRoleDescription(')
    expect(table).not.toContain('row.original.description')
    const form = readFileSync(resolve(app, 'components/access/roles/RolePermissionForm.vue'), 'utf8')
    expect(form).toContain('builtinRoleDescription(')
  })
})
