import { clearAiSessionState } from './aiDraft'

// Every unsent draft is kept in sessionStorage under `liwan.<owner>.draft.`, so ending a session removes them all by
// that convention: no application is named here, and one whose code this tab never loaded is cleared too.
const DRAFT_KEY = /^liwan\.[a-z_]+\.draft\./

/** Sign-out, session expiry and suspension: nothing this user typed stays in the tab for the next one. */
export function clearSessionDrafts(): void {
  clearAiSessionState()
  try {
    for (let index = sessionStorage.length - 1; index >= 0; index--) {
      const key = sessionStorage.key(index)
      if (key && DRAFT_KEY.test(key)) sessionStorage.removeItem(key)
    }
  }
  catch { /* Storage is unavailable, so there is nothing to clear. */ }
}
