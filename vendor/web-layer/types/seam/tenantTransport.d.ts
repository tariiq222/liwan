import type { H3Event } from 'h3'

export function tenantTransport(event: H3Event, configuredUpstream: string, path: string): Promise<Response>
export function withUpstreamSlot<T>(run: (signal: AbortSignal) => Promise<T>, event?: H3Event): Promise<T>
export function boundedTenantBody(event: H3Event, maxBytes?: number): Promise<Buffer | undefined>
export function withTenantBody<T>(event: H3Event, scope: 'session', run: () => Promise<T>): Promise<T>
