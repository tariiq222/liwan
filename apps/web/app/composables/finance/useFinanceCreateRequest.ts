/** One creation intent survives a lost answer; a changed payload, identity or confirmed save starts another. */
export function useFinanceCreateRequest<T, R>(request: (body: T, key: string) => Promise<R>) {
  const { me } = useMe()
  let attempt: { signature: string; key: string } | undefined
  return async (body: T): Promise<R> => {
    const owner = me.value ? [me.value.company.id, me.value.id] : null
    const signature = JSON.stringify([owner, body])
    if (attempt?.signature !== signature) attempt = { signature, key: crypto.randomUUID() }
    const current = attempt
    const result = await request(body, current.key)
    if (attempt === current) attempt = undefined
    return result
  }
}
