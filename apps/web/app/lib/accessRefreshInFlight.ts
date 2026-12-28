import { nextTick } from 'vue'

export type AccessRefreshInFlightState = {
  inFlight: Promise<void> | null
}

// Register the current reset promise synchronously before any await. Only the
// latest promise may clear `inFlight` — a finally that always nulls it races
// a second refresh that started while the first was pending.
export function beginAccessRefreshInFlight(
  state: AccessRefreshInFlightState,
  work: () => Promise<void>,
): Promise<void> {
  const current = work()
  state.inFlight = current
  const settle = () => {
    if (state.inFlight === current) state.inFlight = null
  }
  void current.then(settle, settle)
  return current
}

export async function drainAccessRefreshInFlight(
  getInFlight: () => Promise<void> | null | undefined,
): Promise<void> {
  await nextTick()
  for (;;) {
    const current = getInFlight()
    if (!current) return
    await current
    await nextTick()
  }
}
