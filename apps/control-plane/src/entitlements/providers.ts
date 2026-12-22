import { billingReleaseSink } from '../commercial/billing-release-sink.js'
import { billingSourceReleaseSink } from '../billing-source/release-sink.js'
import { billingDeletionHolds } from '../commercial/billing-deletion-holds.js'
import type { ReleaseSink } from './sinks.js'
import type { DeletionHoldProvider } from './deletion-holds.js'
import type { ReleaseSource } from './store.js'

/** The only place that names a release source's implementation. */
export function releaseSink(source: ReleaseSource): ReleaseSink {
  switch (source) {
    case 'billing': return billingReleaseSink
    case 'billing_source': return billingSourceReleaseSink
  }
}

/** Every release source's implementation, for the engine's work that is not about one release. */
export function releaseSinks(): ReleaseSink[] {
  return [billingReleaseSink, billingSourceReleaseSink]
}

/** The deletion holds of the commercial source. */
export function deletionHoldProvider(): DeletionHoldProvider {
  return billingDeletionHolds
}
