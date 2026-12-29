import { validSession } from './transport'
import { checkSchema, denied, issuedSchema, issuerSchema, issueSchema, pinSchema, principalSchema, type Principal } from './schema'

type Pin = ReturnType<typeof pinSchema.parse>
type Reference = { pin: Pin; principal: Principal; session: string; reason: string; deadline: number; timer?: ReturnType<typeof setTimeout> }
type Options = {
  issuer: string
  principal: (session: string) => Promise<unknown>
  control: (path: string, actor: Principal, input: Record<string, unknown>) => Promise<unknown>
  now?: () => number
  maxEntries?: number
  timeoutMs?: number
}
const MAX_VISIT_MS = 30 * 60 * 1000

/** References are credentials, never authority: every request asks both authorities again. */
export class SupportBroker {
  private readonly references = new Map<string, Reference>()
  private pending = 0
  private stopped = false
  private readonly now: () => number
  private readonly limit: number
  private readonly timeoutMs: number
  constructor(private readonly options: Options) {
    issuerSchema.parse(options.issuer)
    this.now = options.now ?? Date.now
    this.limit = options.maxEntries ?? 1000
    this.timeoutMs = options.timeoutMs ?? 1500
    if (!Number.isInteger(this.limit) || this.limit < 1 || this.limit > 10000 || this.timeoutMs < 1 || this.timeoutMs > 10000) denied()
  }
  private remove(ref: Reference) {
    if (this.references.get(ref.pin.entry_id) !== ref) return
    clearTimeout(ref.timer)
    this.references.delete(ref.pin.entry_id)
  }
  private prune() {
    for (const ref of this.references.values()) if (this.now() >= ref.deadline) this.remove(ref)
  }
  private async bounded<T>(operation: () => Promise<T>): Promise<T> {
    let timer: ReturnType<typeof setTimeout> | undefined
    try {
      return await Promise.race([operation(), new Promise<never>((_, reject) => {
        timer = setTimeout(() => reject(new Error('support_denied')), this.timeoutMs)
      })])
    } finally { clearTimeout(timer) }
  }
  async issue(session: string, input: unknown): Promise<{ token: string; host: string }> {
    this.prune()
    const parsed = issueSchema.safeParse(input)
    if (this.stopped || !parsed.success || !validSession(session) || this.references.size + this.pending >= this.limit) denied()
    this.pending++
    const started = this.now()
    try {
      const actor = principalSchema.parse(await this.bounded(() => this.options.principal(session)))
      const reply = issuedSchema.parse(await this.bounded(() => this.options.control(
        `/v1/platform/workspaces/${parsed.data.workspace_id}/support/issue`, actor,
        { employee_name: actor.employee_name, reason: parsed.data.reason, staff_grant: actor.staff_grant },
      )))
      if (this.stopped || reply.workspace_id !== parsed.data.workspace_id || reply.expires_at * 1000 <= this.now()
        || reply.expires_at * 1000 > this.now() + 60000 || this.references.has(reply.entry_id)) denied()
      const { token, expires_at: _expires, ...pin } = reply
      const ref: Reference = { pin, principal: actor, session, reason: parsed.data.reason, deadline: started + MAX_VISIT_MS }
      ref.timer = setTimeout(() => this.remove(ref), Math.max(0, ref.deadline - this.now()))
      ref.timer.unref?.()
      this.references.set(pin.entry_id, ref)
      return { token, host: pin.host }
    } catch { return denied() } finally { this.pending-- }
  }
  async check(input: unknown) {
    const parsed = checkSchema.safeParse(input)
    if (!parsed.success || this.stopped) denied()
    const ref = this.references.get(parsed.data.entry_id)
    if (!ref || ref.pin.workspace_id !== parsed.data.workspace_id || ref.pin.database !== parsed.data.database) denied()
    const current = () => this.references.get(ref.pin.entry_id) === ref && !this.stopped && this.now() < ref.deadline
    try {
      if (!current()) denied()
      const [staff, control] = await this.bounded(() => Promise.all([
        this.options.principal(ref.session),
        this.options.control(`/v1/platform/workspaces/${ref.pin.workspace_id}/support/check`, ref.principal,
          { entry_id: ref.pin.entry_id, grant_id: ref.pin.grant_id, staff_grant: ref.principal.staff_grant }),
      ]))
      const actor = principalSchema.parse(staff)
      const pin = pinSchema.parse(control)
      if (!current() || Object.keys(ref.principal).some(key => actor[key as keyof Principal] !== ref.principal[key as keyof Principal])
        || Object.keys(ref.pin).some(key => pin[key as keyof Pin] !== ref.pin[key as keyof Pin])) denied()
      return {
        entry_id: ref.pin.entry_id, workspace_id: ref.pin.workspace_id, issuer: this.options.issuer, subject: actor.actor_subject,
        grant_id: ref.pin.grant_id, employee_id: actor.actor_user_id, employee_name: actor.employee_name, reason: ref.reason,
      }
    } catch {
      // A refusal is terminal. A late concurrent success cannot reinsert or publish this reference.
      this.remove(ref)
      return denied()
    }
  }
  close() { this.stopped = true; for (const ref of this.references.values()) this.remove(ref) }
}
