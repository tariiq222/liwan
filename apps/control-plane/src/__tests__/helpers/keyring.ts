import type { Keyring } from '../../shared/keyring.js'

/** A ring of one test key (the secret is 32 bytes of `fill`), under `id`. */
export const testKeyring = (fill: number, id = 'k1'): Keyring => ({ currentId: id, secrets: new Map([[id, Buffer.alloc(32, fill)]]) })
