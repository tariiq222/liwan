/** Offline synthetic-growth fixtures and recorded cold-task comparisons. No network access. */
import { existsSync, lstatSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, isAbsolute, join, resolve, sep } from 'node:path'
import { pathToFileURL } from 'node:url'
import { createHash } from 'node:crypto'

export const MARKERS = ['LOCALE_BOUNDARY_', 'QUERY_BOUNDARY_', 'PAGE_BOUNDARY_']
const METRICS = ['ready', 'filter', 'detail', 'back', 'startBytes', 'totalBytes']
function requireValue(condition, message) {
  if (!condition) throw new Error(message)
}
function safeAncestry(path, rejectCheckout = false) {
  for (let current = resolve(path); ; current = dirname(current)) {
    requireValue(!existsSync(current) || !lstatSync(current).isSymbolicLink(), `symlink refused: ${current}`)
    if (rejectCheckout) requireValue(!existsSync(join(current, '.git')), `working checkout refused: ${current}`)
    if (dirname(current) === current) break
  }
}

/** Emit an overlay ONLY to a new directory outside every Git checkout. Never copies or edits a checkout. */
export function generateFixtures({ destination, totalApps = 100, existingApps = 22 }) {
  requireValue(typeof destination === 'string' && destination.length > 0, 'destination required')
  requireValue(Number.isInteger(totalApps) && Number.isInteger(existingApps) && existingApps >= 0 && totalApps > existingApps && totalApps <= 1000, 'app counts must satisfy 0 <= existing < total <= 1000')
  const root = resolve(destination)
  safeAncestry(root, true)
  requireValue(!existsSync(root), 'destination must not exist')
  const files = new Map()
  for (let index = 0; index < totalApps - existingApps; index++) {
    const id = `scale${String.fromCharCode(97 + Math.floor(index / 676), 97 + Math.floor(index / 26) % 26, 97 + index % 26)}`
    const modulePath = `apps/web/app/modules/${id}`
    files.set(`${modulePath}/manifest.ts`, `import type { AppManifest } from '../types'
const manifest: AppManifest = {
  id: '${id}', feature: '${id}.enabled', routePrefixes: ['/${id}'],
  rail: [{ id: '${id}', to: '/${id}', labelKey: '${id}.title', icon: 'i-lucide-box', order: ${1500 + index} }],
  nav: [{ to: '/${id}', labelKey: '${id}.title', icon: 'i-lucide-box', shortcut: '', capability: '${id}.items.read' }],
  landing: [{ path: '/${id}', capability: '${id}.items.read' }],
  routeCapabilities: [{ pattern: /^\\/${id}(?:\\/|$)/, capability: '${id}.items.read' }],
  search: [{ id: '${id}-items', labelKey: '${id}.title', icon: 'i-lucide-box', capability: '${id}.items.read', serverSearch: true,
    queryKey: q => ['${id}', q], async search(api, q, offset) { return (await import('./query')).find(api, q, offset) } }],
}
export default manifest
`)
    files.set(`${modulePath}/query.ts`, `import type { AppSearchApi } from '../types'
export async function find(_api: AppSearchApi, q: string, offset: number) {
  return { rows: [{ id: 1, label: 'QUERY_BOUNDARY_${id}' + q + offset, to: '/${id}' }] }
}
`)
    files.set(`apps/web/app/pages/${id}.vue`, `<script setup lang="ts">
const { t } = useI18n()
</script>
<template><div data-growth="PAGE_BOUNDARY_${id}"><h1>{{ t('${id}.title') }}</h1><p>{{ t('${id}.detail0') }}</p></div></template>
`)
    for (const locale of ['ar', 'en']) {
      const data = { title: `${locale === 'ar' ? 'تطبيق' : 'Application'} ${id}` }
      for (let line = 0; line < 100; line++) data[`detail${line}`] = `LOCALE_BOUNDARY_${id} ${createHash('sha256').update(`${locale}:${id}:${line}`).digest('hex')}`
      files.set(`apps/web/i18n/locales/${locale}/${id}.json`, `${JSON.stringify({ [id]: data }, null, 2)}\n`)
    }
  }
  mkdirSync(root) // Exclusive creation prevents accidental reuse of an existing export.
  for (const [path, body] of files) {
    mkdirSync(dirname(join(root, path)), { recursive: true })
    writeFileSync(join(root, path), body, { flag: 'wx' })
  }
  return { totalApps, existingApps, addedApps: totalApps - existingApps, files: [...files.keys()] }
}

function assetPath(path) {
  requireValue(typeof path === 'string' && path.startsWith('/') && !path.startsWith('//') && !path.includes('?') && !path.includes('#'), 'asset path must be an absolute URL pathname only')
  const decoded = decodeURIComponent(path)
  requireValue(!decoded.includes('\\') && !decoded.includes('\0') && decoded.split('/').every(part => part !== '.' && part !== '..'), 'unsafe asset path')
  return decoded.slice(1)
}
function responseBody(file, buildRoot) {
  const relative = assetPath(file.path)
  if (typeof file.body === 'string' || file.body instanceof Uint8Array) return Buffer.from(file.body).toString('utf8')
  requireValue(typeof buildRoot === 'string', `body or buildRoot required for ${file.path}`)
  const root = resolve(buildRoot)
  const path = resolve(root, relative)
  requireValue(path.startsWith(root + sep) && !isAbsolute(relative), 'unsafe build asset path')
  safeAncestry(path)
  requireValue(lstatSync(path).isFile(), `asset is not a file: ${file.path}`)
  return readFileSync(path, 'utf8')
}
function nonnegative(value, name) {
  requireValue(typeof value === 'number' && Number.isFinite(value) && value >= 0, `invalid ${name}`)
  return value
}
function median(values) {
  const ordered = [...values].sort((a, b) => a - b)
  const mid = Math.floor(ordered.length / 2)
  return ordered.length % 2 ? ordered[mid] : (ordered[mid - 1] + ordered[mid]) / 2
}

/** Every downloaded response needs an inline body or matching file in buildRoot (Nuxt public output). */
export function analyzeSamples(samples, { buildRoot } = {}) {
  requireValue(Array.isArray(samples) && samples.length > 0, 'samples required')
  const cohorts = new Map()
  const leaks = []
  for (const sample of samples) {
    requireValue(sample.cold === true && typeof sample.profile === 'string' && sample.profile.length > 0, 'explicit cold measurement profile required')
    requireValue(['ar', 'en'].includes(sample.lang) && Number.isInteger(sample.trial) && sample.trial > 0, 'invalid language or trial')
    requireValue(sample.ok === true && Array.isArray(sample.errors) && sample.errors.length === 0, 'unsuccessful browser sample')
    requireValue(Array.isArray(sample.files) && sample.files.length > 0, 'downloaded files required')
    const key = JSON.stringify([sample.profile, sample.lang])
    if (!cohorts.has(key)) cohorts.set(key, { profile: sample.profile, lang: sample.lang, rows: new Map() })
    const cohort = cohorts.get(key)
    requireValue(!cohort.rows.has(sample.trial), 'duplicate trial')
    const row = Object.fromEntries(METRICS.slice(0, 4).map(metric => [metric, nonnegative(sample[metric], metric)]))
    row.startBytes = 0
    row.totalBytes = 0
    for (const file of sample.files) {
      const bytes = nonnegative(file.bytes, 'encoded response bytes')
      requireValue(typeof file.phase === 'string' && file.phase.length > 0, 'response phase required')
      row.totalBytes += bytes
      if (file.phase === 'start') row.startBytes += bytes
      const body = responseBody(file, buildRoot)
      for (const marker of MARKERS) if (body.includes(marker)) leaks.push({ profile: sample.profile, lang: sample.lang, trial: sample.trial, path: file.path, phase: file.phase, marker })
    }
    cohort.rows.set(sample.trial, row)
  }
  return {
    leaks,
    cohorts: [...cohorts.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([key, cohort]) => ({
      key, profile: cohort.profile, lang: cohort.lang, trials: [...cohort.rows.keys()].sort((a, b) => a - b),
      medians: Object.fromEntries(METRICS.map(metric => [metric, median([...cohort.rows.values()].map(row => row[metric]))])),
    })),
  }
}

/** Budget limits apply independently to every task metric and both encoded-byte totals. */
export function compareProfiles(baseline, candidate, budget) {
  requireValue(budget && Number.isFinite(budget.maxSlowdownPercent) && budget.maxSlowdownPercent >= 0 && Number.isFinite(budget.maxExtraBytes) && budget.maxExtraBytes >= 0, 'explicit nonnegative budget required')
  requireValue(JSON.stringify(baseline.cohorts.map(x => [x.key, x.trials])) === JSON.stringify(candidate.cohorts.map(x => [x.key, x.trials])), 'profiles, languages and trial sets must match')
  const cohorts = baseline.cohorts.map((base, index) => {
    const next = candidate.cohorts[index]
    const metrics = Object.fromEntries(METRICS.map(metric => {
      const before = base.medians[metric]
      const after = next.medians[metric]
      const delta = after - before
      const slowdownPercent = before === 0 ? (after === 0 ? 0 : null) : delta / before * 100
      const passed = metric.endsWith('Bytes') ? delta <= budget.maxExtraBytes : after <= before * (1 + budget.maxSlowdownPercent / 100)
      return [metric, { baseline: before, candidate: after, delta, slowdownPercent, passed }]
    }))
    return { profile: base.profile, lang: base.lang, trials: base.trials, metrics }
  })
  return { passed: baseline.leaks.length === 0 && candidate.leaks.length === 0 && cohorts.every(cohort => Object.values(cohort.metrics).every(metric => metric.passed)), budget, cohorts, baselineLeaks: baseline.leaks, candidateLeaks: candidate.leaks }
}

function readSamples(path) {
  return readFileSync(path, 'utf8').split('\n').filter(line => line.trim()).map(line => JSON.parse(line))
}
function main(args) {
  const [command, ...rest] = args
  if (command === 'generate' && rest.length >= 1 && rest.length <= 3) return generateFixtures({ destination: rest[0], totalApps: rest[1] === undefined ? 100 : Number(rest[1]), existingApps: rest[2] === undefined ? 22 : Number(rest[2]) })
  if (command === 'analyze' && rest.length >= 1 && rest.length <= 2) return analyzeSamples(readSamples(rest[0]), { buildRoot: rest[1] })
  if (command === 'compare' && (rest.length === 3 || rest.length === 5)) return compareProfiles(analyzeSamples(readSamples(rest[0]), { buildRoot: rest[3] }), analyzeSamples(readSamples(rest[1]), { buildRoot: rest[4] }), JSON.parse(readFileSync(rest[2], 'utf8')))
  throw new Error('Usage: startupGrowth.mjs generate NEW_DIR [totalApps] [existingApps] | analyze samples.ndjson [build-public-dir] | compare baseline.ndjson candidate.ndjson budget.json [baseline-public candidate-public]')
}
if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  try {
    const result = main(process.argv.slice(2))
    process.stdout.write(`${JSON.stringify(result, null, 2)}\n`)
    if (result.passed === false || result.leaks?.length > 0) process.exitCode = 1
  } catch (error) {
    process.stderr.write(`${error.message}\n`)
    process.exitCode = 1
  }
}
