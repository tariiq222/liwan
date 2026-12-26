/** Exclusive phone ownership and same-identity tab messaging. SIP stays in useSoftphone. */
export interface PhoneStorage {
  getItem: (key: string) => string | null
  setItem: (key: string, value: string) => void
  removeItem: (key: string) => void
}

export interface PhoneChannel {
  postMessage: (message: unknown) => void
  close: () => void
  addEventListener: (type: 'message', listener: (event: { data: unknown }) => void) => void
  removeEventListener: (type: 'message', listener: (event: { data: unknown }) => void) => void
}

export interface PhoneLocks {
  request: (name: string, options: { mode: 'exclusive'; ifAvailable: true }, callback: (lock: object | null) => Promise<void>) => Promise<void>
}

interface Lease { tabId: string; expiresAt: number }

interface LeadershipOptions {
  scope: string
  tabId: string
  storage: PhoneStorage | null
  locks: PhoneLocks | null
  createChannel: (name: string) => PhoneChannel | null
  now: () => number
  leaseTtlMs: number
  heartbeatMs: number
  onLeader: () => Promise<void>
  onFollower: () => void
  onUnavailable: () => void
  onMessage: (event: { data: unknown }) => void
}

export function createPhoneLeadership(options: LeadershipOptions) {
  const { tabId, scope, storage, locks, now } = options
  const leaseKey = `liwan-softphone-leader:${scope}`
  let channel: PhoneChannel | null = null
  let timer: ReturnType<typeof setInterval> | null = null
  let leaseFailureTimer: ReturnType<typeof setTimeout> | null = null
  let leaseExpiresAt = 0
  let blocked = false
  let active = false
  let leader = false
  let claiming: Promise<void> | null = null
  let releaseLock: (() => void) | null = null

  function post(message: unknown) {
    try { channel?.postMessage(message) } catch {
      // Polling still detects a closed leader; never grant ownership from a message.
    }
  }

  function readLease(): Lease | null {
    if (!storage) throw new Error('Phone coordination storage unavailable')
    const raw = storage.getItem(leaseKey)
    if (!raw) return null
    const parsed: unknown = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object'
      || !('tabId' in parsed) || typeof parsed.tabId !== 'string'
      || !('expiresAt' in parsed) || typeof parsed.expiresAt !== 'number' || !Number.isFinite(parsed.expiresAt)) {
      throw new Error('Invalid phone coordination lease')
    }
    return { tabId: parsed.tabId, expiresAt: parsed.expiresAt }
  }

  function writeLease() {
    if (!storage) throw new Error('Phone coordination storage unavailable')
    storage.setItem(leaseKey, JSON.stringify({ tabId, expiresAt: now() + options.leaseTtlMs }))
    const confirmed = readLease()
    if (confirmed?.tabId !== tabId) return false
    leaseExpiresAt = confirmed.expiresAt
    if (leaseFailureTimer) clearTimeout(leaseFailureTimer)
    leaseFailureTimer = null
    return true
  }

  function unavailable() {
    if (!active) return
    blocked = true
    leader = false
    if (timer) clearInterval(timer)
    timer = null
    if (leaseFailureTimer) clearTimeout(leaseFailureTimer)
    leaseFailureTimer = null
    options.onUnavailable()
  }

  function follow() {
    leader = false
    if (leaseFailureTimer) clearTimeout(leaseFailureTimer)
    leaseFailureTimer = null
    options.onFollower()
    post({ type: 'state-request', tabId })
  }

  async function claimWithStorage() {
    const existing = readLease()
    if (existing && existing.tabId !== tabId && existing.expiresAt > now()) {
      follow()
      return
    }
    if (!writeLease()) { follow(); return }
    // Recheck after other contenders have run, before any credential-rotating POST.
    await Promise.resolve()
    if (!active) return
    if (readLease()?.tabId !== tabId) { follow(); return }
    leader = true
    await options.onLeader()
  }

  function claimWithLock(): Promise<void> {
    return new Promise((resolve) => {
      // Do not await request: its callback retains the exclusive lock for the entire leader lifetime.
      void locks!.request(leaseKey, { mode: 'exclusive', ifAvailable: true }, async (lock) => {
        if (!active) { resolve(); return }
        if (!lock) { follow(); resolve(); return }
        leader = true
        const held = new Promise<void>((release) => { releaseLock = release })
        try {
          await Promise.race([options.onLeader(), held])
          resolve()
          await held
        } finally {
          releaseLock = null
          resolve()
        }
      }).catch(() => { unavailable(); resolve() })
    })
  }

  function claim(): Promise<void> {
    if (!active || leader) return Promise.resolve()
    if (claiming) return claiming
    blocked = false
    monitor()
    const next = (locks ? claimWithLock() : claimWithStorage()).catch(unavailable)
    claiming = next.finally(() => { claiming = null })
    return claiming
  }

  function onMessage(event: { data: unknown }) {
    if (!active) return
    const message = event.data as { type?: string; tabId?: string } | null
    if (!message || message.tabId === tabId) return
    options.onMessage(event)
    if (message.type === 'leader-released' && active && !leader) void claim()
  }

  async function start() {
    if (active) return claim()
    active = true
    try { channel = options.createChannel(`liwan-softphone:${scope}`) } catch { channel = null }
    channel?.addEventListener('message', onMessage)
    await claim()
  }

  function monitor() {
    if (timer || !active || blocked) return
    timer = setInterval(() => {
      if (!active) return
      if (!leader) { void claim(); return }
      if (locks) return
      try {
        const lease = readLease()
        if (lease && lease.tabId !== tabId && lease.expiresAt > now()) {
          follow()
        } else if (!writeLease()) {
          follow()
        }
      } catch {
        // Keep a healthy call through a transient error, but never outlive the last confirmed lease.
        if (leaseExpiresAt <= now()) { unavailable(); return }
        if (!leaseFailureTimer) leaseFailureTimer = setTimeout(unavailable, leaseExpiresAt - now())
      }
    }, options.heartbeatMs)
  }

  function stop(notify: boolean) {
    active = false
    if (timer) clearInterval(timer)
    timer = null
    if (leaseFailureTimer) clearTimeout(leaseFailureTimer)
    leaseFailureTimer = null
    const wasLeader = leader
    leader = false
    releaseLock?.()
    if (wasLeader && !locks) {
      try {
        if (readLease()?.tabId === tabId) storage?.removeItem(leaseKey)
      } catch {
        // An unreadable lease must expire; never remove another tab's lease.
      }
    }
    if (wasLeader && notify) post({ type: 'leader-released', tabId })
    channel?.removeEventListener('message', onMessage)
    try { channel?.close() } catch {
      // Ownership and its timers have already been released even if the browser channel is gone.
    }
    channel = null
  }

  return { start, claim, stop, post, isUnavailable: () => blocked }
}
