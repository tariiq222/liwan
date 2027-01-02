/** Lab compile boundary: remote effect construction is unavailable, including when a caller forgets its injected simulation. */
export function createDemoEffects(): never { throw new Error('lab_remote_effects_refused') }
export class DemoEffectFailure extends Error {
  constructor(readonly code: string, readonly ended: boolean) { super(code) }
}
/** Queue shape only. This bundle contains no vendor alert consumer, channel or administration surface. */
export const VENDOR_ALERT_KIND = 'vendor.alert'
