/** The page pieces the reveal needs, passed in so the logic stays free of router and DOM globals. */
export interface SettingsRevealDeps {
  doc: Pick<Document, 'getElementById'>
  /** Navigates to the current page with this hash, resolving once the route has changed. */
  open: (hash: string) => Promise<unknown>
}

const ANCHOR = '.liwan-settings-anchor[id]'

/**
 * The id a settings page's route hash must name to open the tab that holds a card: the outermost anchor around it, which
 * is the manifest part (a part can hold several cards, such as `leave-policy` inside `leave`). The card itself when it
 * sits in no larger anchor.
 */
export function settingsPartId(card: Element): string {
  let part = card
  for (let outer = part.parentElement?.closest(ANCHOR); outer; outer = outer.parentElement?.closest(ANCHOR)) part = outer
  return part.id
}

/** Brings a card whose tab is closed into view by naming its part in the route hash; a visible card needs nothing. */
export async function revealSettingsCard(id: string, { doc, open }: SettingsRevealDeps): Promise<void> {
  const card = doc.getElementById(id)
  if (!card || card.getClientRects().length) return
  await open(`#${settingsPartId(card)}`)
}
