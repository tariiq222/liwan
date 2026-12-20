import { describe, expect, it } from 'vitest'
import { RECEIPT_MAX_BYTES } from '@liwan/commercial-contracts'
import { accountActor, formatFileSize, receiptDownloadPath, receiptProblem, RECEIPT_ACCEPT, REJECTION_REASONS, transferReviewState } from '../vendorTransfers'

describe('receiptProblem', () => {
  it('accepts a PDF, a JPEG and a PNG up to 5 MB', () => {
    for (const type of ['application/pdf', 'image/jpeg', 'image/png']) {
      expect(receiptProblem({ type, size: 1 })).toBeNull()
      expect(receiptProblem({ type, size: RECEIPT_MAX_BYTES })).toBeNull()
    }
    expect(RECEIPT_ACCEPT).toBe('application/pdf,image/jpeg,image/png')
  })
  it('names what is wrong with any other file', () => {
    expect(receiptProblem({ type: 'text/html', size: 10 })).toBe('type')
    expect(receiptProblem({ type: 'image/svg+xml', size: 10 })).toBe('type')
    expect(receiptProblem({ type: '', size: 10 })).toBe('type')
    expect(receiptProblem({ type: 'application/pdf', size: 0 })).toBe('empty')
    expect(receiptProblem({ type: 'application/pdf', size: RECEIPT_MAX_BYTES + 1 })).toBe('size')
  })
})

describe('formatFileSize', () => {
  it('shows kilobytes below a megabyte and one decimal of megabytes above', () => {
    expect(formatFileSize(183_500, 'en')).toBe('179 KB')
    expect(formatFileSize(1, 'en')).toBe('1 KB')
    expect(formatFileSize(1_572_864, 'en')).toBe('1.5 MB')
  })
})

describe('transferReviewState', () => {
  const pending = { state: 'pending' as const, recorded_by: 'account:9' }
  it('lets finance decide a pending transfer someone else recorded', () => {
    expect(transferReviewState(pending, { canReview: true, accountId: 1 })).toEqual({ kind: 'available' })
  })
  it('hides the actions and says why when the reviewer recorded the transfer', () => {
    expect(transferReviewState(pending, { canReview: true, accountId: 9 })).toEqual({ kind: 'self' })
  })
  it('hides everything without the finance grant, without a transfer, or once it is decided', () => {
    expect(transferReviewState(pending, { canReview: false, accountId: 1 })).toEqual({ kind: 'hidden' })
    expect(transferReviewState(null, { canReview: true, accountId: 1 })).toEqual({ kind: 'hidden' })
    expect(transferReviewState({ ...pending, state: 'approved' }, { canReview: true, accountId: 1 })).toEqual({ kind: 'hidden' })
    expect(transferReviewState({ ...pending, state: 'rejected' }, { canReview: true, accountId: 1 })).toEqual({ kind: 'hidden' })
  })
  it('never treats an unknown account as the recorder', () => {
    expect(accountActor(null)).toBeNull()
    expect(transferReviewState(pending, { canReview: true, accountId: null })).toEqual({ kind: 'available' })
  })
})

describe('constants', () => {
  it('lists the five rejection reasons the contract names', () => {
    expect([...REJECTION_REASONS]).toEqual(['not_received', 'amount_mismatch', 'receipt_invalid', 'wrong_account', 'duplicate'])
  })
  it('builds the download path through the proxy', () => {
    expect(receiptDownloadPath('a b')).toBe('/api/vendor/v1/commercial/receipts/a%20b')
  })
})
