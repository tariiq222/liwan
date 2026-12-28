import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPhoneLeadership, type PhoneLocks } from '../app/composables/telephony/phoneLeadership'
import { FakeBroadcastHub, FakePhoneLocks, type FakeBroadcastChannel } from './phoneTabFakes'

const HEARTBEAT_MS = 4_000
const LATENCY_MS = 5
const LOCK_NAME = 'liwan-softphone-leader:7:1'

interface Browser { hub: FakeBroadcastHub; locks: PhoneLocks | null }

function openTab({ hub, locks }: Browser, tabId: string, now = () => Date.now()) {
  let channel!: FakeBroadcastChannel
  const tab = {
    tabId,
    leads: false,
    timesLed: 0,
    onCall: false,
    unavailable: false,
    freeze: () => channel.freeze(),
    wake: () => channel.wake(),
    leadership: createPhoneLeadership({
      scope: '7:1', tabId, locks, now, heartbeatMs: HEARTBEAT_MS,
      createChannel: (name) => { channel = hub.open(name); return channel },
      isOnCall: () => tab.onCall,
      // The previous leader's call stays in its tab.
      onLeader: async () => { tab.leads = true; tab.timesLed += 1; tab.onCall = false },
      onFollower: () => { tab.leads = false },
      onUnavailable: () => { tab.unavailable = true },
      onMessage: () => {},
    }),
  }
  return tab
}

type Tab = ReturnType<typeof openTab>

const leaders = (tabs: Tab[]) => tabs.filter(tab => tab.leads).map(tab => tab.tabId)

/** Starts every tab in the same instant and lets the first election finish. */
async function startTogether(tabs: Tab[]) {
  const started = Promise.all(tabs.map(tab => tab.leadership.start()))
  await vi.advanceTimersByTimeAsync(2_000)
  await started
}

describe.each([
  { mechanism: 'Web Locks', createLocks: () => new FakePhoneLocks() },
  { mechanism: 'a channel election', createLocks: () => null },
])('phone leadership through $mechanism', ({ createLocks }) => {
  let browser: Browser
  let tabs: Tab[]

  beforeEach(() => {
    vi.useFakeTimers()
    browser = { hub: new FakeBroadcastHub(LATENCY_MS), locks: createLocks() }
    // Opened out of id order, so that winning by opening first and winning by id are different outcomes.
    tabs = ['b', 'a', 'c'].map(tabId => openTab(browser, tabId))
  })
  afterEach(() => {
    for (const tab of tabs) tab.leadership.stop(false)
    vi.useRealTimers()
  })

  it('elects exactly one of the tabs opened in the same instant', async () => {
    await startTogether(tabs)
    expect(leaders(tabs)).toHaveLength(1)
    expect(tabs.reduce((sum, tab) => sum + tab.timesLed, 0)).toBe(1)
  })

  it('keeps the leader when another tab opens later', async () => {
    await startTogether([tabs[0]!])
    await startTogether([tabs[1]!, tabs[2]!])
    await vi.advanceTimersByTimeAsync(60_000)
    expect(leaders(tabs)).toEqual(['b'])
    expect(tabs[0]!.timesLed).toBe(1)
  })

  it('hands over to exactly one follower when the leader closes', async () => {
    await startTogether([tabs[0]!])
    await startTogether([tabs[1]!, tabs[2]!])
    tabs[0]!.leadership.stop(true)
    tabs[0]!.leads = false
    await vi.advanceTimersByTimeAsync(2_000)
    expect(leaders(tabs)).toHaveLength(1)
    expect(tabs[1]!.timesLed + tabs[2]!.timesLed).toBe(1)
  })

  it('replaces a frozen leader with exactly one follower, and the old leader steps down when it wakes', async () => {
    await startTogether([tabs[0]!])
    await startTogether([tabs[1]!, tabs[2]!])
    tabs[0]!.freeze()
    await vi.advanceTimersByTimeAsync(14_000)
    expect(tabs[1]!.timesLed + tabs[2]!.timesLed).toBe(1)
    tabs[0]!.wake()
    await vi.advanceTimersByTimeAsync(20_000)
    expect(leaders(tabs)).toEqual(['a'])
  })

  it('does not replace a silent leader during its call until the silence is far longer', async () => {
    await startTogether([tabs[0]!])
    await startTogether([tabs[1]!, tabs[2]!])
    for (const tab of tabs) tab.onCall = true
    tabs[0]!.freeze()
    await vi.advanceTimersByTimeAsync(50_000)
    expect(leaders(tabs)).toEqual(['b'])
    await vi.advanceTimersByTimeAsync(20_000)
    expect(tabs[1]!.timesLed + tabs[2]!.timesLed).toBe(1)
  })
})

describe('phone leadership', () => {
  beforeEach(() => { vi.useFakeTimers() })
  afterEach(() => { vi.useRealTimers() })

  it('gives a crashed leader\'s lock to one follower without waiting for a heartbeat', async () => {
    const locks = new FakePhoneLocks()
    const browser = { hub: new FakeBroadcastHub(LATENCY_MS), locks }
    const [crashed, ...followers] = ['a', 'b', 'c'].map(tabId => openTab(browser, tabId))
    await startTogether([crashed!, ...followers])
    crashed!.freeze()
    locks.release(LOCK_NAME)
    await vi.advanceTimersByTimeAsync(0)
    expect(leaders(followers)).toEqual(['b'])
  })

  it('without Web Locks, keeps the leader on a call when a frozen tab and its successor meet', async () => {
    const browser = { hub: new FakeBroadcastHub(LATENCY_MS), locks: null }
    const old = openTab(browser, 'b')
    const successor = openTab(browser, 'a')
    await startTogether([old])
    old.freeze()
    await startTogether([successor])
    old.onCall = true
    old.wake()
    await vi.advanceTimersByTimeAsync(HEARTBEAT_MS)
    expect(leaders([old, successor])).toEqual(['b'])
    expect(old.timesLed).toBe(1)
  })

  it('without Web Locks, a leader that wakes with its call still up takes over from a successor that mirrored that call', async () => {
    const browser = { hub: new FakeBroadcastHub(LATENCY_MS), locks: null }
    const old = openTab(browser, 'b')
    const successor = openTab(browser, 'a')
    await startTogether([old])
    await startTogether([successor])
    old.onCall = true
    successor.onCall = true
    old.freeze()
    await vi.advanceTimersByTimeAsync(70_000)
    expect(successor.leads).toBe(true)
    old.wake()
    await vi.advanceTimersByTimeAsync(HEARTBEAT_MS)
    expect(leaders([old, successor])).toEqual(['b'])
    expect(old.timesLed).toBe(1)
    old.leadership.stop(false)
    successor.leadership.stop(false)
  })

  it('with Web Locks, a replaced leader steps down on its successor\'s message, before its lost lock is reported', async () => {
    const browser = { hub: new FakeBroadcastHub(LATENCY_MS), locks: new FakePhoneLocks(60_000) }
    const old = openTab(browser, 'b')
    const successor = openTab(browser, 'a')
    await startTogether([old])
    await startTogether([successor])
    old.freeze()
    await vi.advanceTimersByTimeAsync(14_000)
    expect(leaders([old, successor])).toEqual(['b', 'a'])
    old.wake()
    expect(leaders([old, successor])).toEqual(['a'])
    await vi.advanceTimersByTimeAsync(80_000)
    expect(leaders([old, successor])).toEqual(['a'])
    old.leadership.stop(false)
    successor.leadership.stop(false)
  })

  it('without Web Locks, a candidate that was blocked asks again instead of trusting its late timer', async () => {
    const browser = { hub: new FakeBroadcastHub(LATENCY_MS), locks: null }
    let lateBy = 0
    const blocked = openTab(browser, 'c', () => Date.now() + lateBy)
    const other = openTab(browser, 'b')
    const starting = Promise.all([blocked.leadership.start(), blocked.freeze(), other.leadership.start()])
    lateBy = 10_000
    await vi.advanceTimersByTimeAsync(1_600)
    expect(other.leads).toBe(true)
    expect(blocked.timesLed).toBe(0)
    blocked.wake()
    await starting
    await vi.advanceTimersByTimeAsync(HEARTBEAT_MS)
    expect(leaders([blocked, other])).toEqual(['b'])
    expect(blocked.timesLed).toBe(0)
    blocked.leadership.stop(false)
    other.leadership.stop(false)
  })

  it('reports a refused lock and recovers on the next claim', async () => {
    const locks = new FakePhoneLocks()
    vi.spyOn(locks, 'request').mockRejectedValueOnce(new Error('denied'))
    const tab = openTab({ hub: new FakeBroadcastHub(LATENCY_MS), locks }, 'a')
    await tab.leadership.start()
    expect(tab).toMatchObject({ unavailable: true, leads: false })
    await tab.leadership.claim()
    expect(tab.leads).toBe(true)
    tab.leadership.stop(false)
  })
})
