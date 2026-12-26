import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { Pool } from 'pg'
import { sendWorkspaceDelayNotices, WORKSPACE_DELAY_MINUTES } from '../commercial/workspace-delay-notice.js'
import { migrate } from '../db.js'
import { url } from './commercial-helpers.js'
import { byHandSubscription, foundedWorkspace } from './helpers/founded-workspace.js'

const suite = url ? describe : describe.skip
suite('the late notice of a founded workspace', () => {
  const pool = new Pool({ connectionString: url })
  const LATE = WORKSPACE_DELAY_MINUTES + 1
  beforeAll(async () => { await migrate(pool) })
  afterAll(async () => { await pool.end() })
  /** Runs the notices twice; the database is shared, so only the mail to these customers is counted. */
  const mailed = async (...workspaces: { login: string }[]) => {
    const mail = { send: vi.fn(async (_message: { to: string }) => ({ accepted: true as const, provider_message_id: 'x' })) }
    for (let run = 0; run < 2; run++) await sendWorkspaceDelayNotices(pool, { now: new Date(), mail })
    return mail.send.mock.calls.map(([message]) => message.to).filter(to => workspaces.some(({ login }) => to.includes(login)))
  }

  it('goes once to the frozen administrator, counted from the creation of the onboarding', async () => {
    const late = await foundedWorkspace(pool, 'Late', { stage: 'verifying', status: 'founding', ageMinutes: LATE })
    const failed = await foundedWorkspace(pool, 'Late and failed', { stage: 'needs_intervention', ageMinutes: LATE })
    // Its customer record is two days old and its onboarding a few minutes.
    const young = await foundedWorkspace(pool, 'Young', { stage: 'queued', ageMinutes: WORKSPACE_DELAY_MINUTES - 2 })
    expect((await mailed(late, failed, young)).sort()).toEqual([late.login, failed.login].sort())
  })

  it('skips a delivered workspace, a suspended or ended subscription and a row kept by hand', async () => {
    const byHand = await byHandSubscription(pool), before = await byHand.row()
    const skipped = [
      await foundedWorkspace(pool, 'Delivered', { delivered: true, ageMinutes: LATE }),
      await foundedWorkspace(pool, 'Suspended', { stage: 'verifying', status: 'suspended', ageMinutes: LATE }),
      await foundedWorkspace(pool, 'Ended', { stage: 'verifying', status: 'ended', ageMinutes: LATE }),
    ]
    expect(await mailed(...skipped)).toEqual([])
    expect(await byHand.row()).toEqual(before)
  })
})
