/** The company and user a write, or its retry key, belongs to. */
export function identityKey(me: ReturnType<typeof useMe>['me']['value']): string {
  return me ? `${me.company.id}:${me.id}` : 'anonymous'
}

/** One write intent survives a lost answer; a changed payload, identity or confirmed save starts another. */
export function useFinanceCreateRequest<T, R>(request: (body: T, key: string) => Promise<R>) {
  const { me } = useMe()
  let attempt: { signature: string; key: string } | undefined
  return async (body: T): Promise<R> => {
    const signature = JSON.stringify([identityKey(me.value), body])
    if (attempt?.signature !== signature) attempt = { signature, key: crypto.randomUUID() }
    const current = attempt
    const result = await request(body, current.key)
    if (attempt === current) attempt = undefined
    return result
  }
}
