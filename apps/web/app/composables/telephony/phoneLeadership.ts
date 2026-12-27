/**
 * Elects the one browser tab that owns the phone of an identity; SIP itself stays in useSoftphone.
 *
 * With Web Locks the browser grants ownership: followers queue for the lock and get it as soon as the leader's tab
 * closes or crashes. Without them (an insecure origin) tabs elect a leader over the channel. Either way followers ping
 * the leader, and a leader that stays silent is replaced. A browser with neither has no peers to coordinate with, so its
 * tab leads alone.
 */
export interface PhoneChannel {
  postMessage: (message: unknown) => void
  close: () => void
  addEventListener: (type: 'message', listener: (event: { data: unknown }) => void) => void
  removeEventListener: (type: 'message', listener: (event: { data: unknown }) => void) => void
}

interface PhoneLockOptions {
  mode: 'exclusive'
  ifAvailable?: boolean
  steal?: boolean
  signal?: AbortSignal
}

export interface PhoneLocks {
  request: (name: string, options: PhoneLockOptions, callback: (lock: object | null) => Promise<void>) => Promise<void>
}

/** `claim`: a candidate asks for objections. `ping`: a follower checks the leader. `leader`: the answer to both. */
type LeadershipMessage =
  | { type: 'claim' | 'ping' | 'leader-released'; tabId: string }
  | { type: 'leader'; tabId: string; since: number; onCall: boolean }

interface LeadershipOptions {
  scope: string
  tabId: string
  locks: PhoneLocks | null
  createChannel: (name: string) => PhoneChannel | null
  now: () => number
  heartbeatMs: number
  /** This tab's view of the phone: its own call when it leads, the leader's mirrored call when it follows. */
  isOnCall: () => boolean
  onLeader: () => Promise<void>
  onFollower: () => void
  onUnavailable: () => void
  onMessage: (event: { data: unknown }) => void
}

type Role = 'joining' | 'following' | 'leading' | 'unavailable' | 'stopped'

/** How long a candidate waits for objections. Answers are message events, which hidden tabs handle without throttling. */
const CLAIM_WINDOW_MS = 1_500
/** Unanswered pings after which a leader counts as frozen. Counted, not timed, because hidden tabs throttle timers. */
const SILENT_PINGS = 2
/** A busy tab still carries its call's audio, so replacing it during a call needs much longer silence. */
const SILENT_PINGS_ON_CALL = 15

export function createPhoneLeadership(options: LeadershipOptions) {
  const { tabId, locks, now } = options
  const lockName = `liwan-softphone-leader:${options.scope}`
  let role: Role = 'joining'
  let channel: PhoneChannel | null = null
  let heartbeat: ReturnType<typeof setInterval> | null = null
  let since = 0
  let unansweredPings = 0
  let claiming: Promise<void> | null = null
  let endCandidacy: ((won: boolean) => void) | null = null
  let queuedRequest: AbortController | null = null
  let releaseLock: (() => void) | null = null

  // Closures change the role across awaits; reading it through a call keeps TypeScript from narrowing it.
  const is = (expected: Role) => role === expected

  function post(message: unknown) {
    try { channel?.postMessage(message) } catch {
      // A message that cannot leave this tab reads as silence on the other side, which the pings already handle.
    }
  }

  function send(message: LeadershipMessage) {
    post(message)
  }

  function announce(onCall = options.isOnCall()) {
    send({ type: 'leader', tabId, since, onCall })
  }

  async function lead() {
    role = 'leading'
    since = now()
    endCandidacy?.(false)
    // Until onLeader runs, isOnCall still mirrors the previous leader's call, which this tab does not carry.
    announce(false)
    await options.onLeader()
  }

  function follow() {
    if (is('following')) return
    role = 'following'
    unansweredPings = 0
    options.onFollower()
    releaseLock?.()
    if (locks) queueForLock()
  }

  function becomeUnavailable() {
    if (is('stopped')) return
    role = 'unavailable'
    options.onUnavailable()
  }

  function queueForLock() {
    queuedRequest = new AbortController()
    void holdLock({ signal: queuedRequest.signal })
  }

  /** Holds the lock for as long as this tab leads. Settles once the tab leads, or once it is known that it does not. */
  function holdLock(request: Omit<PhoneLockOptions, 'mode'>): Promise<void> {
    return new Promise((settle) => {
      let granted = false
      const onGrant = async (lock: object | null) => {
        if (is('stopped')) return
        if (!lock) { follow(); return }
        granted = true
        const held = new Promise<void>((release) => { releaseLock = release })
        await Promise.race([lead(), held])
        settle()
        await held
      }
      Promise.resolve()
        .then(() => locks!.request(lockName, { mode: 'exclusive', ...request }, onGrant))
        .catch(() => {
          if (is('stopped') || request.signal?.aborted) return
          // A granted request rejects when another tab took the lock while this one was frozen.
          if (granted) follow()
          else becomeUnavailable()
        })
        .finally(settle)
    })
  }

  /** Resolves true when no leader and no candidate with a smaller tab id answered within the claim window. */
  function winElection(): Promise<boolean> {
    return new Promise((resolve) => {
      let timer: ReturnType<typeof setTimeout>
      endCandidacy = (won) => {
        clearTimeout(timer)
        endCandidacy = null
        resolve(won)
      }
      const openRound = (isSecondRound: boolean) => {
        send({ type: 'claim', tabId })
        const deadline = now() + CLAIM_WINDOW_MS
        timer = setTimeout(() => {
          // A late timer means this tab was blocked and may hold unread objections: ask once more while awake.
          const wasBlocked = now() > deadline + CLAIM_WINDOW_MS
          if (wasBlocked && !isSecondRound) openRound(true)
          else endCandidacy?.(true)
        }, CLAIM_WINDOW_MS)
      }
      openRound(false)
    })
  }

  function claimOnce(attempt: () => Promise<void>): Promise<void> {
    claiming ??= attempt().finally(() => { claiming = null })
    return claiming
  }

  async function join() {
    if (locks) { await holdLock({ ifAvailable: true }); return }
    if (!channel || await winElection()) await lead()
    else if (!is('stopped')) follow()
  }

  async function replaceSilentLeader() {
    if (!await winElection()) return
    if (!locks) { await lead(); return }
    queuedRequest?.abort()
    await holdLock({ steal: true })
  }

  function claim(): Promise<void> {
    if (is('stopped') || is('leading')) return Promise.resolve()
    return claimOnce(join)
  }

  function beat() {
    if (is('leading')) { announce(); return }
    if (!is('following') || claiming || !channel) return
    if (unansweredPings >= (options.isOnCall() ? SILENT_PINGS_ON_CALL : SILENT_PINGS)) {
      void claimOnce(replaceSilentLeader)
      return
    }
    unansweredPings += 1
    send({ type: 'ping', tabId })
  }

  /**
   * Whether this leader stays when a frozen one wakes and meets its successor. Without Web Locks the call wins, then
   * the newer leader. With them the newer leader already took the lock, so nothing can be kept: the accepted price is
   * that a leader whose main thread was blocked for about a minute during a call loses that call when it wakes.
   */
  function outranks(rival: { tabId: string; since: number; onCall: boolean }) {
    if (locks) return since >= rival.since
    const onCall = options.isOnCall()
    if (onCall !== rival.onCall) return onCall
    if (since !== rival.since) return since > rival.since
    return tabId < rival.tabId
  }

  function onLeaderHeard(rival: { tabId: string; since: number; onCall: boolean }) {
    if (is('leading')) {
      if (!outranks(rival)) follow()
      else if (!locks) announce()
      return
    }
    unansweredPings = 0
    endCandidacy?.(false)
  }

  function onClaimHeard(candidateId: string) {
    if (is('leading')) { announce(); return }
    if (!endCandidacy) return
    if (tabId < candidateId) { send({ type: 'claim', tabId }); return }
    unansweredPings = 0
    endCandidacy(false)
  }

  function onMessage(event: { data: unknown }) {
    const message = event.data as LeadershipMessage | null
    if (is('stopped') || !message || message.tabId === tabId) return
    switch (message.type) {
      case 'leader': onLeaderHeard(message); return
      case 'claim': onClaimHeard(message.tabId); return
      case 'ping': if (is('leading')) announce(); return
      // With Web Locks the queued request already receives the released lock.
      case 'leader-released': if (!locks && is('following')) void claim(); return
      default: options.onMessage(event)
    }
  }

  async function start() {
    if (!heartbeat) {
      channel = options.createChannel(`liwan-softphone:${options.scope}`)
      channel?.addEventListener('message', onMessage)
      heartbeat = setInterval(beat, options.heartbeatMs)
    }
    await claim()
  }

  function stop(notify: boolean) {
    const wasLeading = is('leading')
    role = 'stopped'
    if (heartbeat) clearInterval(heartbeat)
    endCandidacy?.(false)
    queuedRequest?.abort()
    releaseLock?.()
    if (wasLeading && notify) send({ type: 'leader-released', tabId })
    channel?.removeEventListener('message', onMessage)
    channel?.close()
    channel = null
  }

  return { start, claim, stop, post, isUnavailable: () => is('unavailable') }
}
