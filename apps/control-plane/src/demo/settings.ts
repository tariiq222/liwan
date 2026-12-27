// The settings of the demo engine and every constant its files share. The lifetimes are also written into the visitor's mail and pages.

export type DemoSettings = {
  secret: string
  maxConcurrent: number
  cooldownDays: number
  mailDailyLimit: number
  crmUrl: string
  crmKey: string
  crmQuoteKey?: string
}

export const CODE_TTL_MINUTES = 10
export const CODE_MAX_ATTEMPTS = 5
export const STATUS_TTL_MINUTES = 30
export const HANDOFF_TTL_MINUTES = 5
export const SESSION_HOURS = 24
export const INTAKE_WINDOW_HOURS = 24

export const MAX_QUOTES_PER_DEMO = 5
/** The life of the status secret: a visitor who waited longer can no longer learn that the demo is ready. */
export const CLONE_TIMEOUT_MINUTES = STATUS_TTL_MINUTES
export const MAX_CLONE_FAILURES = 2
/** A re-entry whose rotation still fails this long after it was asked for is given up. */
export const ROTATE_GIVE_UP_MINUTES = 5
export const DROP_ALERT_FAILURES = 5
export const DELIVERY_RETENTION_HOURS = 48
export const SESSION_RETENTION_DAYS = 30

export const LEASE_SECONDS = 120
export const LEASE_HEARTBEAT_MS = 15_000
export const MAINTENANCE_EVERY_MS = 60_000
/** A classification file that stays away while the probes succeed asks for a new probe at most this often. */
export const CLASSIFICATION_HINT_EVERY_MS = 60 * 60_000

const MINUTE_MS = 60_000
/** The clone's limit covers a demo template that is still to be built from its base template (DEMO_BUILD_WORST_CASE_SECONDS). */
export const EFFECT_TIMEOUT_MS = { clone: 45 * MINUTE_MS, rotate_credentials: 5 * MINUTE_MS, extend: 5 * MINUTE_MS, drop: 10 * MINUTE_MS } as const
