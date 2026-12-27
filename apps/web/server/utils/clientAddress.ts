import { isIP } from 'node:net'

/** The field the edge sets from the visitor's socket address and the guard passes to this server on every tenant route, so its
 * presence says nothing about the route. The control plane reads the same name, signed with the call that carries it. */
export const CLIENT_ADDRESS_HEADER = 'x-liwan-client-ip'
const HEXTETS = 8
const NETWORK_HEXTETS = 4
const MAPPED_IPV4_PREFIX = '0:0:0:0:0:ffff'

/** The eight 16-bit groups of a valid IPv6 address, a dotted IPv4 tail included. */
function hextetsOf(address: string): number[] {
  const groups = (part: string) => part ? part.split(':').flatMap((group) => {
    if (!group.includes('.')) return [parseInt(group, 16)]
    const [a, b, c, d] = group.split('.').map(Number) as [number, number, number, number]
    return [a << 8 | b, c << 8 | d]
  }) : []
  const [head, tail] = address.split('::') as [string, string?]
  const [leading, trailing] = [groups(head), groups(tail ?? '')]
  return [...leading, ...Array<number>(HEXTETS - leading.length - trailing.length).fill(0), ...trailing]
}

/** The key of a valid IPv6 address: one subscriber usually holds a whole /64, so its neighbours are one client. */
function ipv6Key(address: string): string {
  const hextets = hextetsOf(address)
  const inHex = (part: number[]) => part.map(hextet => hextet.toString(16)).join(':')
  if (inHex(hextets.slice(0, 6)) !== MAPPED_IPV4_PREFIX) return `net:${inHex(hextets.slice(0, NETWORK_HEXTETS))}`
  return `ip:${hextets.slice(6).flatMap(hextet => [hextet >> 8, hextet & 0xff]).join('.')}`
}

/** A plain IP address: no padding, no zone id. */
export function isPlainIp(value: string | undefined): value is string {
  return !!value && value === value.trim() && !value.includes('%') && isIP(value) !== 0
}

/** One key per client, however its address is written. A value that is not a plain IP address names no client. */
export function clientAddressKey(address: string | undefined): string | undefined {
  if (!isPlainIp(address)) return undefined
  return isIP(address) === 4 ? `ip:${address}` : ipv6Key(address)
}
