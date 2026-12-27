// A session the API ends while a tab is open: a suspended tenant (`tenant_suspended`) or an expired demo
// (`demo_expired`). Odoo answers the first request with that reason and ends the session, so every later request
// only sees a generic session refusal. This latch keeps the reason for the tab, so the user lands on one clear
// state instead of a bare login form and stray toasts.
// Browser only: a module-level latch on the server would be shared between users' requests, so there it never
// latches and never reads as latched.

import { watch, type Ref } from 'vue'

const TENANT_SUSPENDED = 'tenant_suspended'
export const DEMO_EXPIRED = 'demo_expired'
export type SessionEndReason = typeof TENANT_SUSPENDED | typeof DEMO_EXPIRED

/** The reason a refusal code names for the end of the session, or null for any other code. */
export function sessionEndReason(code: unknown): SessionEndReason | null {
  return code === TENANT_SUSPENDED || code === DEMO_EXPIRED ? code : null
}

/**
 * Where an ended session goes: the public site's page for an expired demo, as an absolute URL, when one is
 * configured; otherwise the login page, which explains the reason.
 */
export function sessionEndLocation(reason: SessionEndReason, demoExpiredUrl: string | null) {
  if (reason === DEMO_EXPIRED && demoExpiredUrl) return demoExpiredUrl
  return { path: '/login', query: { reason } }
}

let ended: SessionEndReason | null = null
let listener: ((reason: SessionEndReason) => void) | undefined
const inBrowser = () => typeof window !== 'undefined'

export function endedSessionReason(): SessionEndReason | null {
  return inBrowser() ? ended : null
}

/** Records why the session ended; only the first report of a tab notifies the listener. */
export function reportSessionEnd(reason: SessionEndReason): void {
  if (!inBrowser() || ended) return
  ended = reason
  listener?.(reason)
}

/** A new session (the user signed in again) starts without the latch. */
export function clearSessionEnd(): void {
  ended = null
}

export function onSessionEnd(handler: (reason: SessionEndReason) => void): void {
  listener = handler
}

/** Keeps a toast list empty once the session ended: late refusals of earlier requests must not toast. */
export function dropToastsAfterSessionEnd(toasts: Ref<unknown[]>): void {
  watch(toasts, list => { if (list.length && endedSessionReason()) toasts.value = [] })
}
