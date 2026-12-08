/**
 * A rotatable keyring of sealing secrets: `id:secret,id:secret` in one variable and the id new values are sealed under in another.
 * The id grammar and the shape are the AI service's (apps/ai-service tenant_config.py), so every store of the platform rotates the same way.
 */
export const KEY_ID = /^[a-z0-9_-]{1,32}$/
export const MIN_SECRET_BYTES = 32

export type Keyring = { readonly currentId: string; readonly secrets: ReadonlyMap<string, Buffer> }
/** The two environment variables of one ring. */
export type KeyringNames = { readonly keys: string; readonly currentId: string }

/** The ring the environment describes; undefined when both variables are unset, a refusal (never a partial ring) otherwise. */
export function parseKeyring(env: Record<string, string | undefined>, names: KeyringNames): Keyring | undefined {
  const raw = env[names.keys]?.trim() ?? ''
  const currentId = env[names.currentId]?.trim() ?? ''
  if (!raw && !currentId) return undefined
  const secrets = new Map<string, Buffer>()
  for (const entry of raw.split(',')) {
    const separator = entry.indexOf(':')
    const id = entry.slice(0, Math.max(separator, 0)).trim()
    const secret = separator < 0 ? '' : entry.slice(separator + 1)
    if (!KEY_ID.test(id) || Buffer.byteLength(secret) < MIN_SECRET_BYTES) throw new Error(`${names.keys} must list id:secret pairs with ids of [a-z0-9_-]{1,32} and secrets of at least ${MIN_SECRET_BYTES} bytes`)
    if (secrets.has(id)) throw new Error(`${names.keys} lists a key id twice`)
    const bytes = Buffer.from(secret)
    if ([...secrets.values()].some(other => other.equals(bytes))) throw new Error(`${names.keys} reuses a secret under multiple key ids`)
    secrets.set(id, bytes)
  }
  if (!secrets.has(currentId)) throw new Error(`${names.currentId} must name one of the ids in ${names.keys}`)
  return { currentId, secrets }
}
