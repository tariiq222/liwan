import { describe, expect, it } from 'vitest'
import { clientKey } from '../clientAddress'

const TENANT = 'tenant-a'

describe('client key', () => {
  it('keeps an IPv4 address and tells two apart', () => {
    expect(clientKey('203.0.113.7', TENANT)).toBe('ip:203.0.113.7')
    expect(clientKey('203.0.113.8', TENANT)).toBe('ip:203.0.113.8')
  })

  it.each(['::ffff:203.0.113.7', '::FFFF:cb00:7107', '0:0:0:0:0:ffff:203.0.113.7'])('reads the IPv4 address mapped in %s', (address) => {
    expect(clientKey(address, TENANT)).toBe('ip:203.0.113.7')
  })

  it.each(['2001:db8:0:1::', '2001:db8:0:1::7', '2001:0DB8:0000:0001:ffff:ffff:ffff:ffff', '2001:db8::1:0:0:0:9', '2001:db8:0:1::203.0.113.7'])('gives %s the key of its /64', (address) => {
    expect(clientKey(address, TENANT)).toBe('net:2001:db8:0:1')
  })

  it('tells two /64 networks apart, and the loopback from a mapped address', () => {
    expect(clientKey('2001:db8:0:2::7', TENANT)).toBe('net:2001:db8:0:2')
    expect(clientKey('::1', TENANT)).toBe('net:0:0:0:0')
  })

  it.each([undefined, '', 'unknown', '203.0.113', '203.0.113.007', '203.0.113.7, 198.51.100.9', ' 203.0.113.7', '[2001:db8::1]', 'fe80::1%eth0', '2001:db8::1::2'])('takes %j as no address: the tenant pays, or without one the fixed key', (address) => {
    expect(clientKey(address, TENANT)).toBe('tenant:tenant-a')
    expect(clientKey(address, undefined)).toBe('none')
  })

  it('never reads a tenant id as an address', () => {
    expect(clientKey(undefined, '203.0.113.7')).not.toBe(clientKey('203.0.113.7', undefined))
  })
})
