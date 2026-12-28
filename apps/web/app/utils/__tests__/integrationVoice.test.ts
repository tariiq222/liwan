import { describe, expect, it } from 'vitest'
import { callDuration, callIsFinal, callRecipient, callAgent } from '../integrationVoice'

describe('callIsFinal', () => {
  it('keeps polling a call while it rings or is live', () => {
    for (const state of ['initiated', 'ringing', 'in_progress'] as const) expect(callIsFinal({ state })).toBe(false)
  })
  it('stops on every settled state, including unconfirmed', () => {
    for (const state of ['completed', 'busy', 'no_answer', 'failed', 'canceled', 'unconfirmed'] as const) expect(callIsFinal({ state })).toBe(true)
  })
})

describe('callDuration', () => {
  it('formats a length as m:ss and gives null while the call has not ended', () => {
    expect(callDuration(null)).toBeNull()
    expect(callDuration(0)).toBe('0:00')
    expect(callDuration(51)).toBe('0:51')
    expect(callDuration(140)).toBe('2:20')
    expect(callDuration(3600)).toBe('60:00')
  })
})


describe('bridge call display', () => {
  it('uses the customer leg as recipient and the initially dialed leg as agent', () => {
    const bridge = { mode: 'bridge' as const, to: '+966501111111', bridge_to: '+966502222222' }
    expect(callRecipient(bridge)).toBe('+966502222222')
    expect(callAgent(bridge)).toBe('+966501111111')
    expect(callRecipient({ ...bridge, mode: 'speak' })).toBe('+966501111111')
    expect(callAgent({ ...bridge, mode: 'speak' })).toBeNull()
  })
})
