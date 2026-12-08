import { describe,expect,it } from 'vitest'
import { reconcileAfterFailure } from '../shared/odoo-adapter.js'

describe('reconcile after a failed shared apply',()=>{
  it('sweeps after a failure that may have left plaintext behind',()=>{
    for(const code of ['shared_effect_unverified','authority_lost','backup_key_unavailable'])
      expect(reconcileAfterFailure('backup',Error(code))).toBe(true)
    expect(reconcileAfterFailure('restore',Error('restore_readback_mismatch'))).toBe(true)
  })

  it('never repairs a refusal that ran no effect',()=>{
    // This refusal happens before the runtime gate, so the attempt wrote nothing to sweep. The effect's own
    // reconcile refuses another attempt's gate or live container and reports `shared_effect_unverified`, so that
    // code is deliberately reconciled and sweeps nothing.
    expect(reconcileAfterFailure('backup',Error('runtime_writer_present'))).toBe(false)
    expect(reconcileAfterFailure('restore',Error('runtime_writer_present'))).toBe(false)
  })

  it('never reconciles a provision job',()=>{
    // Provision writes no backup plaintext; there is nothing of its own to sweep.
    expect(reconcileAfterFailure('provision',Error('anything'))).toBe(false)
    expect(reconcileAfterFailure('provision',Error('runtime_writer_present'))).toBe(false)
  })

  it('treats an error without a code as a possible leftover',()=>{
    expect(reconcileAfterFailure('backup',new Error(''))).toBe(true)
    expect(reconcileAfterFailure('backup','not an error')).toBe(true)
  })
})
