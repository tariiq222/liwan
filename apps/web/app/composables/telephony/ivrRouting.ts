import type { TelephonyBusinessHours, TelephonyDestination, TelephonyDestinationWrite, TelephonyIvrConfig, TelephonyLine } from '@liwan/contracts'

type RoutingLine = Pick<TelephonyLine, 'id' | 'numbers'>
export interface IvrNode { id: string; kind: 'did' | 'hours' | 'closed' | 'menu' | 'option' | 'fallback' | 'direct'; label: string; column: number; row: number; menuKey?: string; lineId?: number; number?: string; digit?: string; destination?: TelephonyDestinationWrite | null; promptId?: number | null }
export interface IvrEdge { from: string; to: string; kind: 'next' | 'open' | 'closed' | 'digit' | 'fallback'; label?: string }
export interface IvrGraph { nodes: IvrNode[]; edges: IvrEdge[] }
export const emptyIvr = (): TelephonyIvrConfig => ({ menus: [], bindings: [], closedPromptId: null })
const storedDestination = (value: TelephonyDestination | null): TelephonyDestinationWrite | null => {
  if (!value) return null
  if (value.type === 'extension') return value.extension ? { type: 'extension', extensionId: value.extension.id } : null
  if (value.type === 'queue') return value.queue ? { type: 'queue', queueId: value.queue.id } : null
  if (value.type === 'announcement') return { type: 'announcement', announcement: value.announcement! }
  if (value.type === 'external') return { type: 'external', number: value.number! }
  return { type: 'hangup' }
}
/** All configured branches, including menus not yet bound to a number. Node ids also select the editor and simulation path. */
export function ivrGraph(config: TelephonyIvrConfig, lines: RoutingLine[], hours: TelephonyBusinessHours | undefined): IvrGraph {
  const nodes: IvrNode[] = []; const edges: IvrEdge[] = []
  let row = 0
  for (const line of lines) for (const did of line.numbers) {
    const suffix = `${line.id}:${did.number}`
    const id = `did:${suffix}`
    nodes.push({ id, kind: 'did', label: did.number, column: 0, row, lineId: line.id, number: did.number })
    let from = id
    if (did.followBusinessHours && hours?.closedDestination) {
      from = `hours:${suffix}`
      nodes.push({ id: from, kind: 'hours', label: hours.timezone, column: 1, row, lineId: line.id, number: did.number })
      nodes.push({ id: `closed:${suffix}`, kind: 'closed', label: '', column: 2, row: row + 1, promptId: config.closedPromptId, destination: storedDestination(hours.closedDestination) })
      edges.push({ from: id, to: from, kind: 'next' }, { from, to: `closed:${suffix}`, kind: 'closed' })
    }
    const binding = config.bindings.find(item => item.lineId === line.id && item.number === did.number)
    if (binding) edges.push({ from, to: `menu:${binding.menuKey}`, kind: from === id ? 'next' : 'open' })
    else {
      const direct = `direct:${suffix}`
      nodes.push({ id: direct, kind: 'direct', label: '', column: 2, row, destination: storedDestination(did.destination), lineId: line.id, number: did.number })
      edges.push({ from, to: direct, kind: from === id ? 'next' : 'open' })
    }
    row += 2
  }
  row = 0
  for (const menu of config.menus) {
    const id = `menu:${menu.key}`
    nodes.push({ id, kind: 'menu', label: menu.name, column: 2, row, menuKey: menu.key, promptId: menu.promptId })
    for (const [index, option] of menu.options.entries()) {
      const to = `option:${menu.key}:${option.digit}`
      nodes.push({ id: to, kind: 'option', label: option.digit, column: 3, row: row + index, menuKey: menu.key, digit: option.digit, destination: option.destination })
      edges.push({ from: id, to, kind: 'digit', label: option.digit })
    }
    const fallback = `fallback:${menu.key}`
    nodes.push({ id: fallback, kind: 'fallback', label: '', column: 3, row: row + menu.options.length, menuKey: menu.key, destination: menu.fallback })
    edges.push({ from: id, to: fallback, kind: 'fallback' })
    row += menu.options.length + 2
  }
  // Keep the hours/direct branches clear of menu nodes in the same column.
  const menuRows = Math.max(0, ...nodes.filter(node => node.menuKey).map(node => node.row + 1))
  for (const node of nodes) if ((node.kind === 'closed' || node.kind === 'direct') && config.menus.length) node.row += menuRows
  return { nodes, edges }
}
/** Focus one incoming number or one menu without hiding any of its outcomes. */
export function focusIvrGraph(graph: IvrGraph, target: string): IvrGraph {
  if (target === ':all' || !graph.nodes.some(node => node.id === target)) return graph
  const reachable = new Set<string>()
  const visit = (id: string) => {
    if (reachable.has(id)) return
    reachable.add(id)
    for (const edge of graph.edges) if (edge.from === id) visit(edge.to)
  }
  visit(target)
  const selected = graph.nodes.filter(node => reachable.has(node.id))
  const columns = [...new Set(selected.map(node => node.column))].sort((a, b) => a - b)
  const branches = selected.filter(node => node.kind === 'option' || node.kind === 'fallback')
  const branchRows = new Map(branches.map((node, index) => [node.id, index]))
  return {
    nodes: selected.map(node => ({ ...node, column: columns.indexOf(node.column), row: node.kind === 'closed' ? Math.max(1, branches.length) : branchRows.get(node.id) ?? 0 })),
    edges: graph.edges.filter(edge => reachable.has(edge.from) && reachable.has(edge.to)),
  }
}
export interface IvrSimulation { reason: 'invalid' | 'media' | 'exception' | 'closed' | 'direct' | 'digit' | 'fallback'; destination: TelephonyDestinationWrite | null; promptId?: number | null; path: string[]; attempts?: number }
/** Date/time are company-local wall time (not browser time); date overrides always precede weekday windows. */
export function simulateIvr(config: TelephonyIvrConfig, line: RoutingLine, hours: TelephonyBusinessHours | undefined, number: string, date: string, time: string, digits: string[], mediaAvailable = true): IvrSimulation {
  const did = line.numbers.find(item => item.number === number)
  const path = [`did:${line.id}:${number}`]
  if (!did || !/^\d{4}-\d{2}-\d{2}$/.test(date) || Number.isNaN(Date.parse(`${date}T12:00:00Z`)) || new Date(`${date}T12:00:00Z`).toISOString().slice(0, 10) !== date || !/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(time)) return { reason: 'invalid', destination: null, path: [] }
  if (did.followBusinessHours && hours?.closedDestination) {
    path.push(`hours:${line.id}:${number}`)
    const override = hours.exceptions.find(item => item.date === date)
    const day = (new Date(`${date}T12:00:00Z`).getUTCDay() + 6) % 7
    const windows = override?.windows ?? hours.weekly.filter(item => item.day === day)
    const minute = Number(time.slice(0, 2)) * 60 + Number(time.slice(3))
    if (!windows.some(item => item.startMinute <= minute && minute < item.endMinute)) {
      path.push(`closed:${line.id}:${number}`)
      return { reason: override ? 'exception' : 'closed', destination: storedDestination(hours.closedDestination), promptId: config.closedPromptId, path }
    }
  }
  const binding = config.bindings.find(item => item.lineId === line.id && item.number === number)
  const menu = config.menus.find(item => item.key === binding?.menuKey)
  if (!menu) return { reason: 'direct', destination: storedDestination(did.destination), path: [...path, `direct:${line.id}:${number}`] }
  path.push(`menu:${menu.key}`)
  if (!mediaAvailable) return { reason: 'media', destination: menu.fallback, promptId: menu.promptId, path: [...path, `fallback:${menu.key}`], attempts: 0 }
  for (let attempt = 0; attempt < menu.attempts; attempt++) {
    const option = menu.options.find(item => item.digit === digits[attempt])
    if (option) return { reason: 'digit', destination: option.destination, promptId: menu.promptId, path: [...path, `option:${menu.key}:${option.digit}`], attempts: attempt + 1 }
  }
  return { reason: 'fallback', destination: menu.fallback, promptId: menu.promptId, path: [...path, `fallback:${menu.key}`], attempts: menu.attempts }
}
export function promptReferences(id: number, configs: TelephonyIvrConfig[]): string[] {
  return [...new Set(configs.flatMap(config => [...config.menus.filter(menu => menu.promptId === id).map(menu => menu.name), ...(config.closedPromptId === id ? ['closed'] : [])]))]
}
export function validatePromptFile(file: { name: string; size: number }): 'format' | 'size' | null {
  if (!/\.(wav|mp3)$/i.test(file.name)) return 'format'
  if (file.size <= 0 || file.size > 5 * 1024 * 1024) return 'size'
  return null
}
