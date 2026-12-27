import { beforeEach, expect, it, vi } from 'vitest'
import type { Pool } from 'pg'
import { runSharedWorker } from './job-runner.js'
import { dispatchSharedOnce } from './job-dispatcher.js'
import type { ReleaseAdmission } from './release-admission.js'
vi.mock('./job-dispatcher.js',()=>({dispatchSharedOnce:vi.fn()}))
beforeEach(()=>vi.resetAllMocks())
const pool={} as Pool
const adapter={observe:vi.fn(),applyFenced:vi.fn()}
it('interrupts an already pending idle timer without claiming again',async()=>{
  vi.useFakeTimers()
  const abort=new AbortController()
  const remove=vi.spyOn(abort.signal,'removeEventListener')
  try {
    vi.mocked(dispatchSharedOnce).mockResolvedValue({state:'idle'})
    const running=runSharedWorker({pool,adapter,signal:abort.signal})
    await vi.advanceTimersByTimeAsync(0)
    expect(vi.getTimerCount()).toBe(1)
    abort.abort()
    await running
    expect(vi.getTimerCount()).toBe(0)
    expect(remove).toHaveBeenCalledWith('abort',expect.any(Function))
    expect(dispatchSharedOnce).toHaveBeenCalledTimes(1)
  } finally {abort.abort();remove.mockRestore();vi.useRealTimers()}
})
it('backs off a classified database disconnect and aborts without another dispatch',async()=>{
  vi.useFakeTimers()
  const abort=new AbortController()
  try {
    vi.mocked(dispatchSharedOnce).mockRejectedValue(Object.assign(new Error('synthetic disconnect'),{code:'08006'}))
    const running=runSharedWorker({pool,adapter,signal:abort.signal})
    await vi.advanceTimersByTimeAsync(999)
    expect(dispatchSharedOnce).toHaveBeenCalledTimes(1)
    expect(vi.getTimerCount()).toBe(1)
    abort.abort();await running
    expect(vi.getTimerCount()).toBe(0)
    expect(dispatchSharedOnce).toHaveBeenCalledTimes(1)
  } finally {abort.abort();vi.useRealTimers()}
})
it('propagates non-transient SQL errors instead of retrying forever',async()=>{
  const error=Object.assign(new Error('synthetic invalid schema'),{code:'42703'})
  vi.mocked(dispatchSharedOnce).mockRejectedValue(error)
  await expect(runSharedWorker({pool,adapter,signal:new AbortController().signal})).rejects.toBe(error)
  expect(dispatchSharedOnce).toHaveBeenCalledTimes(1)
})
it('requires explicitly supplied adapter before dispatch',async()=>{
  await expect(runSharedWorker({pool,signal:new AbortController().signal})).rejects.toThrow('shared_adapter_unavailable')
  expect(dispatchSharedOnce).not.toHaveBeenCalled()
})
it('does not dispatch when already stopped',async()=>{
  const abort=new AbortController();abort.abort()
  await runSharedWorker({pool,adapter,signal:abort.signal})
  expect(dispatchSharedOnce).not.toHaveBeenCalled()
})
it('composes dispatcher with the exact pool and adapter and wakes idle shutdown',async()=>{
  const abort=new AbortController()
  vi.mocked(dispatchSharedOnce).mockImplementation(async()=>{
    queueMicrotask(()=>abort.abort())
    return {state:'idle'}
  })
  await runSharedWorker({pool,adapter,signal:abort.signal})
  expect(dispatchSharedOnce).toHaveBeenCalledExactlyOnceWith(pool,adapter,expect.objectContaining({free:expect.any(Function),stopping:expect.any(AbortSignal)}))
})
it('goes on dispatching beside a running backup, and leaves only after a stop or a fence has ended it with its reason',async()=>{
  for(const by of ['shared_worker_stopping','release_in_progress'] as const){
    vi.mocked(dispatchSharedOnce).mockReset()
    const stop=new AbortController(),fence=new AbortController(),afterDispatch=vi.fn(async()=>{})
    const admission={signal:fence.signal,check:()=>!fence.signal.aborted} as unknown as ReleaseAdmission
    let ended='',ticks=0
    vi.mocked(dispatchSharedOnce).mockImplementation(async(_pool,_adapter,captures)=>{
      if(++ticks===1)captures!.start(()=>new Promise<void>(resolve=>captures!.stopping.addEventListener('abort',()=>setTimeout(()=>{ended=captures!.stopping.reason.message;resolve()},5))))
      if(ticks===4)(by==='release_in_progress'?fence:stop).abort()
      return {state:'verified'}
    })
    await runSharedWorker({pool,adapter,signal:stop.signal,admission,afterDispatch})
    expect(ended).toBe(by)
    expect(ticks).toBe(4);expect(afterDispatch).toHaveBeenCalledTimes(3)
  }
})
it('ends a running backup before it reports a loop that failed',async()=>{
  let ended=''
  vi.mocked(dispatchSharedOnce).mockImplementationOnce(async(_pool,_adapter,captures)=>{
    captures!.start(()=>new Promise<void>(resolve=>captures!.stopping.addEventListener('abort',()=>{ended=captures!.stopping.reason.message;resolve()})))
    return {state:'verified'}
  }).mockRejectedValueOnce(new Error('effect_unknown'))
  await expect(runSharedWorker({pool,adapter,signal:new AbortController().signal})).rejects.toThrow('effect_unknown')
  expect(ended).toBe('shared_worker_stopping')
})
