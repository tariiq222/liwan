import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import { AccessAuditDetailSchema, AccessAuditListSchema, AuditActionSchema } from '../access'

const REPO = fileURLToPath(new URL('../../../../../', import.meta.url))
const ADDONS = readdirSync(join(REPO, 'odoo-addons')).filter(name => name.startsWith('liwan_'))
/** The call that writes an access-log entry, and the company helper that forwards its first argument to it. */
const LOG_CALL = /_liwan_log(?:_company_change)?\(/g
const ACTION_LITERAL = /'([a-z_]+(?:\.[a-z_]+)+)'/g

const pythonSources = (dir: string): string[] =>
  readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return name === 'tests' ? [] : pythonSources(path)
    return name.endsWith('.py') ? [path] : []
  })

/** The action strings among the first argument of every log call: the text up to its first top-level comma. */
const loggedActions = (source: string): string[] => {
  const actions: string[] = []
  for (const match of source.matchAll(LOG_CALL)) {
    let depth = 0
    let end = match.index + match[0].length
    for (; end < source.length; end++) {
      const char = source[end]
      if (char === '(' || char === '[' || char === '{') depth++
      else if (char === ')' || char === ']' || char === '}') {
        if (depth === 0) break
        depth--
      } else if (char === ',' && depth === 0) break
    }
    const argument = source.slice(match.index + match[0].length, end)
    actions.push(...[...argument.matchAll(ACTION_LITERAL)].map(literal => literal[1]!))
    const constant = argument.trim()
    if (/^[A-Z_]+$/.test(constant)) {
      const definition = new RegExp(`^${constant} = '([^']+)'`, 'm').exec(source)
      if (definition) actions.push(definition[1]!)
    }
  }
  return actions
}

describe('access log actions', () => {
  it.each(['company.maintenance_changed', 'login_throttled', 'ai.agent.update', 'ai.setting.apply'])('accepts a serialized %s event in lists and details', (action) => {
    const summary = { id: 1, occurred_at: '2026-12-26T10:00:00Z', actor: null, action, target: { type: 'company', id: 1, name: 'Liwan' }, result: 'succeeded' }
    expect(AccessAuditListSchema.parse({ items: [summary], total: 1 }).items[0]?.action).toBe(action)
    expect(AccessAuditDetailSchema.parse({ ...summary, before: null, after: { revision: 2 }, reason: null }).action).toBe(action)
  })
  it('lists every action the Odoo addons log in the contract enum', () => {
    const logged = new Set(ADDONS.flatMap(addon =>
      pythonSources(join(REPO, 'odoo-addons', addon)).flatMap((path) => {
        const source = readFileSync(path, 'utf8')
        // Other audit stores share the method name; only sources writing the access store belong here.
        return source.includes("['liwan.access.audit']") || source.includes('_liwan_log_company_change') ? loggedActions(source) : []
      }),
    ))
    expect([...logged]).toEqual(expect.arrayContaining(['company.maintenance_changed', 'login_throttled', 'ai.agent.update', 'ai.setting.apply']))
    expect([...logged].filter(action => !AuditActionSchema.options.includes(action as never))).toEqual([])
  })
})
