import { createHmac } from 'node:crypto'
import { readdirSync, readFileSync } from 'node:fs'

// The shared event fixtures of packages/contracts (contract section 15), read in place, never copied.
const DIRECTORY = new URL('../../../../../packages/contracts/fixtures/events/', import.meta.url)

export type EventFixture = {
  name: string
  event: { id: string; type: string; data: Record<string, unknown> } & Record<string, unknown>
  signed: { secret: string; t: number; body: string; header: string }
}

export const FIXTURES: readonly EventFixture[] = readdirSync(DIRECTORY).filter(name => name.endsWith('.json')).sort()
  .map(name => ({ name, ...JSON.parse(readFileSync(new URL(name, DIRECTORY), 'utf8')) as Omit<EventFixture, 'name'> }))

export function fixture(type: string): EventFixture {
  const found = FIXTURES.find(item => item.event.type === type)
  if (!found) throw new Error(`no event fixture for ${type}`)
  return found
}

/** The secret every fixture is signed with (their README). */
export const FIXTURE_SECRET = FIXTURES[0]!.signed.secret

/** The lowercase hex HMAC of the scheme, for bodies the tests build themselves. */
export const digest = (secret: string, t: number, body: string | Buffer) =>
  createHmac('sha256', secret).update(Buffer.concat([Buffer.from(`${t}.`), Buffer.from(body)])).digest('hex')

export const signatureHeader = (secret: string, t: number, body: string | Buffer) => `t=${t},v1=${digest(secret, t, body)}`
