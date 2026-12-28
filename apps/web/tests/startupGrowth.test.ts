import { mkdtempSync, mkdirSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, describe, expect, it } from 'vitest'
import { analyzeSamples, compareProfiles, generateFixtures } from '../scripts/startupGrowth.mjs'

const temporaryRoots: string[] = []
const temporary = () => {
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'startup-growth-')))
  temporaryRoots.push(root)
  return root
}
afterEach(() => {
  for (const root of temporaryRoots.splice(0)) rmSync(root, { recursive: true, force: true })
})
const sample = (overrides = {}) => ({ profile: 'tasks-cold-50-desktop-v1', cold: true, lang: 'ar', trial: 1, ok: true, errors: [], ready: 100, filter: 20, detail: 30, back: 20, files: [{ path: '/_nuxt/start.js', bytes: 100, phase: 'start', body: 'safe' }], ...overrides })
const budget = { maxSlowdownPercent: 25, maxExtraBytes: 20 }

describe('startup growth fixtures', () => {
  it('generates deterministic split application, query, page and locale fixtures', () => {
    const root = temporary()
    const a = generateFixtures({ destination: join(root, 'a'), totalApps: 24, existingApps: 22 })
    const b = generateFixtures({ destination: join(root, 'b'), totalApps: 24, existingApps: 22 })
    expect(a).toEqual(b)
    expect(a.addedApps).toBe(2)
    for (const file of a.files) expect(readFileSync(join(root, 'a', file), 'utf8')).toBe(readFileSync(join(root, 'b', file), 'utf8'))
    expect(readFileSync(join(root, 'a/apps/web/app/modules/scaleaaa/query.ts'), 'utf8')).toContain('QUERY_BOUNDARY_scaleaaa')
    expect(readFileSync(join(root, 'a/apps/web/app/pages/scaleaaa.vue'), 'utf8')).toContain('PAGE_BOUNDARY_scaleaaa')
    expect(readFileSync(join(root, 'a/apps/web/i18n/locales/ar/scaleaaa.json'), 'utf8')).toContain('LOCALE_BOUNDARY_scaleaaa')
  })

  it('refuses existing destinations, working checkouts, symlink ancestry and unbounded counts', () => {
    const root = temporary()
    expect(() => generateFixtures({ destination: root })).toThrow(/exist/)
    mkdirSync(join(root, '.git'))
    expect(() => generateFixtures({ destination: join(root, 'new') })).toThrow(/checkout/)
    const outside = temporary()
    symlinkSync(outside, join(root, 'link'))
    expect(() => generateFixtures({ destination: join(root, 'link/new') })).toThrow(/symlink/)
    expect(() => generateFixtures({ destination: join(outside, 'new'), totalApps: 10001 })).toThrow(/count/)
    expect(() => generateFixtures({ destination: join(outside, 'new'), totalApps: 10, existingApps: 22 })).toThrow(/count/)
  })
})

describe('offline startup analysis', () => {
  it('detects every marker in every phase and file extension, including response buffers', () => {
    const files = ['LOCALE_BOUNDARY_', 'QUERY_BOUNDARY_', 'PAGE_BOUNDARY_'].map((marker, i) => ({ path: `/asset${i}.bin`, phase: 'back', bytes: 9, body: Buffer.from(marker) }))
    expect(analyzeSamples([sample({ files })]).leaks).toHaveLength(3)
  })

  it('resolves recorded local assets and refuses traversal, remote paths, symlinks or missing bodies', () => {
    const root = temporary()
    mkdirSync(join(root, '_nuxt'))
    writeFileSync(join(root, '_nuxt/start.js'), 'PAGE_BOUNDARY_scaleaaa')
    expect(analyzeSamples([sample({ files: [{ path: '/_nuxt/start.js', bytes: 20, phase: 'start' }] })], { buildRoot: root }).leaks).toHaveLength(1)
    for (const path of ['/../secret', '/%2e%2e/secret', 'https://example.com/a.js', '/missing.js']) {
      expect(() => analyzeSamples([sample({ files: [{ path, bytes: 1, phase: 'start' }] })], { buildRoot: root })).toThrow()
    }
    symlinkSync(join(root, '_nuxt/start.js'), join(root, 'link.js'))
    expect(() => analyzeSamples([sample({ files: [{ path: '/link.js', bytes: 1, phase: 'start' }] })], { buildRoot: root })).toThrow(/symlink/)
    expect(() => analyzeSamples([sample({ files: [{ path: '/x.js', bytes: 1, phase: 'start' }] })])).toThrow(/body/)
  })

  it('compares medians and exact bytes with explicit budgets and reports slowdown', () => {
    const base = [sample(), sample({ trial: 2, ready: 200 })]
    const candidate = [sample({ ready: 200 }), sample({ trial: 2, ready: 300 })]
    const report = compareProfiles(analyzeSamples(base), analyzeSamples(candidate), budget)
    expect(report.passed).toBe(false)
    expect(report.cohorts[0].metrics.ready.baseline).toBe(150)
    expect(report.cohorts[0].metrics.ready.slowdownPercent).toBeCloseTo(66.6667)
    expect(compareProfiles(analyzeSamples(base), analyzeSamples(base), budget).passed).toBe(true)
    const bytes = analyzeSamples([sample({ files: [{ path: '/x', bytes: 121, phase: 'start', body: 'safe' }] })])
    expect(compareProfiles(analyzeSamples([sample()]), bytes, budget).passed).toBe(false)
  })

  it('fails closed for leaks, bad samples, mismatched cohorts/trials or absent budgets', () => {
    const base = analyzeSamples([sample()])
    expect(compareProfiles(base, analyzeSamples([sample({ files: [{ path: '/x', bytes: 1, phase: 'start', body: 'QUERY_BOUNDARY_scaleaaa' }] })]), budget).passed).toBe(false)
    for (const bad of [{ cold: false }, { profile: '' }, { ready: NaN }, { ok: false }, { errors: ['hydration'] }, { files: [] }]) expect(() => analyzeSamples([sample(bad)])).toThrow()
    for (const changed of [{ lang: 'en' }, { profile: 'other' }, { trial: 2 }]) expect(() => compareProfiles(base, analyzeSamples([sample(changed)]), budget)).toThrow(/match/)
    expect(() => compareProfiles(base, base, {})).toThrow(/budget/)
    expect(() => analyzeSamples([sample(), sample()])).toThrow(/duplicate/)
  })
})
