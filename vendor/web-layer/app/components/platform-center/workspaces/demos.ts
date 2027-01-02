import { computed, ref, shallowRef, watch, type Ref } from 'vue'
import { platformDemoDropInputSchema, platformDemoExtendInputSchema, type PlatformDemoAction, type PlatformDemoDropInput, type PlatformDemoExtendInput } from '@liwan/commercial-contracts/platform'
import type { PlatformDemo } from '@liwan/commercial-contracts/platform/read'
import { platformCenterErrorKey } from '../../../utils/platformCenter'

export type DemoActionMode = 'extend' | 'drop' | 'cooldown'
export type DemoActionInput = PlatformDemoExtendInput | PlatformDemoDropInput
export type DemoSelection = { demo: PlatformDemo; mode: DemoActionMode; page: number }
export type DemoOutcome = PlatformDemoAction['outcome'] | 'cooldown_already_clear'

export const demoLeadTo = (id: number | null, allowed: boolean) => allowed && id !== null ? `/crm/opportunities/${id}` : null

export function demoRemainingMinutes(demo: PlatformDemo, now: number): number | null {
  return demo.state === 'active' ? Math.max(0, Math.ceil((Date.parse(demo.expires_at) - now) / 60_000)) : null
}

export function demoActionAvailable(demo: PlatformDemo, mode: DemoActionMode, now: number): boolean {
  if (mode === 'extend') return demo.state === 'active' && Date.parse(demo.expires_at) > now
  return mode === 'cooldown' ? demo.state === 'dropped' : demo.state === 'provisioning' || demo.state === 'active'
}

const sameRow = (a: PlatformDemo, b: PlatformDemo) =>
  a.slug === b.slug && a.created_at === b.created_at && a.state === b.state && a.expires_at === b.expires_at && a.extended_count === b.extended_count && a.lead_id === b.lead_id

const isConflict = (cause: unknown) => (cause as { statusCode?: number } | null)?.statusCode === 409

/**
 * Keeps a confirmation bound to the exact row, page and actor who opened it. Leaving the page discards it quietly; a row
 * that changed on the same page refuses it. `actor` names the signed-in person and company, and is null when they may not
 * act. `busy` covers the call and the list refresh that follows it.
 */
export function useDemoActions(options: {
  items: Ref<PlatformDemo[]>; page: Ref<number>; actor: Ref<string | null>; hydrated: Ref<boolean>
  send: (slug: string, action: 'extend' | 'drop', input: DemoActionInput) => Promise<PlatformDemoAction>
  refresh: () => Promise<unknown>; now: () => number
}) {
  const selection = shallowRef<DemoSelection | null>(null)
  const reason = ref('')
  const confirmSlug = ref('')
  const hours = ref(1)
  const busy = ref(false)
  const failureKey = ref<string>()
  const outcome = ref<DemoOutcome>()
  // Moves on every actor change, so an answer that arrives late is never told to someone else.
  let actorEpoch = 0

  const current = () => {
    const selected = selection.value
    return !!selected && demoActionAvailable(selected.demo, selected.mode, options.now()) && options.items.value.some(row => sameRow(row, selected.demo))
  }
  function discard() {
    selection.value = null
    reason.value = ''
    confirmSlug.value = ''
    hours.value = 1
  }
  function close() {
    if (!busy.value) discard()
  }
  function open(demo: PlatformDemo, mode: DemoActionMode) {
    if (busy.value || !options.hydrated.value || options.actor.value === null || !demoActionAvailable(demo, mode, options.now())) return
    discard()
    failureKey.value = undefined
    outcome.value = undefined
    selection.value = { demo: { ...demo }, mode, page: options.page.value }
  }
  const input = computed<DemoActionInput | null>(() => {
    const selected = selection.value
    if (!selected) return null
    if (selected.mode === 'extend') {
      return platformDemoExtendInputSchema.safeParse({ hours: hours.value, expected_expires_at: selected.demo.expires_at, reason: reason.value }).data ?? null
    }
    if (confirmSlug.value !== selected.demo.slug) return null
    return platformDemoDropInputSchema.safeParse({ confirm_slug: confirmSlug.value, clear_cooldown: selected.mode === 'cooldown', reason: reason.value }).data ?? null
  })
  const canSubmit = computed(() => !busy.value && options.hydrated.value && options.actor.value !== null && !!input.value && current())

  async function holdBusy(work: () => Promise<void>) {
    busy.value = true
    try { await work() } finally { busy.value = false }
  }
  async function refreshList(actedAs: number) {
    if (actedAs !== actorEpoch) return
    try { await options.refresh() } catch (cause) {
      if (actedAs === actorEpoch) failureKey.value = platformCenterErrorKey(cause)
    }
  }
  async function refuseStale(actedAs: number) {
    discard()
    failureKey.value = 'platformCenterWorkspaces.demos.errors.conflict'
    await refreshList(actedAs)
  }
  watch(options.page, discard, { flush: 'sync' })
  watch(options.items, () => {
    const selected = selection.value
    if (!selected || busy.value) return
    // The list of another page arrives before the page watcher runs; that is leaving the page, not a changed row.
    if (selected.page !== options.page.value) discard()
    else if (!current()) void holdBusy(() => refuseStale(actorEpoch))
  }, { flush: 'sync', deep: true })
  watch(options.actor, () => {
    actorEpoch += 1
    discard()
    failureKey.value = undefined
    outcome.value = undefined
  }, { flush: 'sync' })

  async function send(selected: DemoSelection, body: DemoActionInput) {
    const actedAs = actorEpoch
    failureKey.value = undefined
    outcome.value = undefined
    try {
      const result = await options.send(selected.demo.slug, selected.mode === 'extend' ? 'extend' : 'drop', body)
      if (result.slug !== selected.demo.slug) throw new Error('Mismatched demo response')
      if (actedAs !== actorEpoch) return
      outcome.value = selected.mode === 'cooldown' && result.outcome === 'already_ended' ? 'cooldown_already_clear' : result.outcome
      discard()
      await refreshList(actedAs)
    } catch (cause) {
      if (actedAs !== actorEpoch) return
      if (isConflict(cause)) await refuseStale(actedAs)
      else failureKey.value = platformCenterErrorKey(cause)
    }
  }
  async function submit() {
    const selected = selection.value
    if (busy.value || !selected) return
    if (!current()) return holdBusy(() => refuseStale(actorEpoch))
    const body = input.value
    if (!canSubmit.value || !body) return
    await holdBusy(() => send(selected, body))
  }
  return { selection, reason, confirmSlug, hours, busy, failureKey, outcome, canSubmit, open, close, submit }
}
