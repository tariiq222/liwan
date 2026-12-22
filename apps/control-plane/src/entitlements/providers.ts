import { billingReleaseSink } from '../commercial/billing-release-sink.js'
import { billingDeletionHolds } from '../commercial/billing-deletion-holds.js'
import type { ReleaseSink } from './sinks.js'
import type { DeletionHoldProvider } from './deletion-holds.js'
import type { ReleaseSource } from './store.js'

/** The only place that names a release source's implementation. */
export function releaseSink(source: ReleaseSource): ReleaseSink {
  switch (source) {
    case 'billing': return billingReleaseSink
  }
}

/** Every release source's implementation, for the engine's work that is not about one release. */
export function releaseSinks(): ReleaseSink[] {
  return [billingReleaseSink]
}

/** The deletion holds of the commercial source. */
export function deletionHoldProvider(): DeletionHoldProvider {
  return billingDeletionHolds
}
