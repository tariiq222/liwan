import { readdirSync, readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

const FOLDER = new URL('../', import.meta.url)

/** Every TypeScript file of src/billing-source, the tests included. */
function sources(directory: URL): URL[] {
  return readdirSync(directory, { withFileTypes: true }).flatMap(entry =>
    entry.isDirectory() ? sources(new URL(`${entry.name}/`, directory)) : entry.name.endsWith('.ts') ? [new URL(entry.name, directory)] : [])
}

describe('billing source imports', () => {
  it('never imports @liwan/contracts: the control plane reads the event fixtures as files and keeps its own zod', () => {
    const offenders = sources(FOLDER).filter(file => /from\s+['"]@liwan\/contracts(\/|['"])/.test(readFileSync(file, 'utf8')) || /import\(\s*['"]@liwan\/contracts/.test(readFileSync(file, 'utf8')))
    expect(offenders.map(file => file.pathname)).toEqual([])
  })
})
