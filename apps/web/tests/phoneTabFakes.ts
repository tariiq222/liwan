import type { PhoneChannel, PhoneLocks } from '../app/composables/telephony/phoneLeadership'

interface QueuedLock { name: string; run: () => void }

/** The navigator.locks contract the phone relies on: one holder per name, a queue, `ifAvailable`, `steal` and `signal`. */
export class FakePhoneLocks implements PhoneLocks {
  /** Rejects the holder's request, as the browser does when its lock is stolen. */
  held = new Map<string, (reason: Error) => void>()
  private queue: QueuedLock[] = []

  /** How late a robbed holder learns about it, as when its tab was frozen. */
  constructor(private evictionDelayMs = 0) {}

  async request(name: string, options: Parameters<PhoneLocks['request']>[1], callback: Parameters<PhoneLocks['request']>[2]) {
    await Promise.resolve()
    if (options.steal) {
      const evict = this.held.get(name)
      this.held.delete(name)
      const reason = new DOMException('The lock was stolen', 'AbortError')
      if (this.evictionDelayMs) setTimeout(() => evict?.(reason), this.evictionDelayMs)
      else evict?.(reason)
    }
    if (this.held.has(name)) {
      if (options.ifAvailable) return callback(null)
      await this.waitFor(name, options.signal)
    }
    const evicted = new Promise<void>((_resolve, reject) => { this.held.set(name, reject) })
    const evict = this.held.get(name)
    try { await Promise.race([callback({ name }), evicted]) } finally {
      if (this.held.get(name) === evict) this.release(name)
    }
  }

  private waitFor(name: string, signal: AbortSignal | undefined) {
    return new Promise<void>((run, reject) => {
      const entry = { name, run }
      this.queue.push(entry)
      signal?.addEventListener('abort', () => {
        this.queue = this.queue.filter(other => other !== entry)
        reject(new DOMException('The request was aborted', 'AbortError'))
      })
    })
  }

  /** Also what the browser does by itself when the holder's tab closes or crashes. */
  release(name: string) {
    this.held.delete(name)
    const next = this.queue.find(entry => entry.name === name)
    if (!next) return
    this.queue = this.queue.filter(entry => entry !== next)
    next.run()
  }
}

export class FakeBroadcastHub {
  private channels = new Map<string, Set<FakeBroadcastChannel>>()

  /** With a latency, messages of tabs acting in the same instant cross each other, as they do in a browser. */
  constructor(private latencyMs = 0) {}

  open(name: string): FakeBroadcastChannel {
    const channel = new FakeBroadcastChannel(name, this)
    if (!this.channels.has(name)) this.channels.set(name, new Set())
    this.channels.get(name)!.add(channel)
    return channel
  }

  deliver(sender: FakeBroadcastChannel, data: unknown) {
    for (const peer of this.channels.get(sender.name) ?? []) {
      if (peer === sender) continue
      if (this.latencyMs) setTimeout(() => peer.receive(data), this.latencyMs)
      else peer.receive(data)
    }
  }

  close(channel: FakeBroadcastChannel) {
    this.channels.get(channel.name)?.delete(channel)
  }
}

export class FakeBroadcastChannel implements PhoneChannel {
  private closed = false
  private frozen = false
  private unread: unknown[] = []
  private listeners = new Set<(event: { data: unknown }) => void>()

  constructor(public name: string, private hub: FakeBroadcastHub) {}

  /** A frozen tab says nothing and reads nothing until it wakes. */
  freeze() { this.frozen = true }

  wake() {
    this.frozen = false
    for (const data of this.unread.splice(0)) this.receive(data)
  }

  postMessage(message: unknown) {
    if (this.closed || this.frozen) return
    this.hub.deliver(this, JSON.parse(JSON.stringify(message)))
  }

  addEventListener(_type: 'message', listener: (event: { data: unknown }) => void) {
    this.listeners.add(listener)
  }

  removeEventListener(_type: 'message', listener: (event: { data: unknown }) => void) {
    this.listeners.delete(listener)
  }

  receive(data: unknown) {
    if (this.frozen) { this.unread.push(data); return }
    for (const listener of [...this.listeners]) listener({ data })
  }

  close() {
    this.closed = true
    this.hub.close(this)
  }
}
