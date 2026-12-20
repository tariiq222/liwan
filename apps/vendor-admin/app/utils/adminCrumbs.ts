import type { ShellCrumb } from '@liwan/ui/app/types/shell'

interface CrumbLevel { label: string, to: string }

/** The header trail: rail section, then the page title; the section links back once the page is deeper than the section. */
export function adminCrumbs(input: { section: CrumbLevel | null, title: string | null }): ShellCrumb[] {
  const { section, title } = input
  const deeper = Boolean(title && title !== section?.label)
  const trail: ShellCrumb[] = []
  if (section) trail.push({ label: section.label, to: deeper ? section.to : undefined })
  if (title && deeper) trail.push({ label: title })
  return trail
}
