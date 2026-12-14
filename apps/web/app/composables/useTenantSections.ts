/**
 * The tenant's own switches for the optional sections of its applications (`<app>.<section>` to on/off), published by
 * the application that owns the settings and read through the identity (`useMe`). One map per request, so the server
 * render and the client agree. A section nobody published is open: the server enforces every switch.
 */
export function useTenantSections() {
  return useState<Record<string, boolean>>('tenant-sections', () => ({}))
}
