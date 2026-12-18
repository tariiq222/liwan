/** A line of a transfer or count form: the product picked and the number typed (null while the field is empty). */
export interface DraftLine { productId: number; name: string; quantity: number | null }

/** The lines after adding a product once: a product already on the form is not added twice. `initial` is what the new line starts at. */
export function addDraftLine(lines: readonly DraftLine[], line: { productId: number; name: string }, initial: number | null): DraftLine[] {
  return lines.some(existing => existing.productId === line.productId) ? [...lines] : [...lines, { ...line, quantity: initial }]
}

export const removeDraftLine = (lines: readonly DraftLine[], productId: number): DraftLine[] => lines.filter(line => line.productId !== productId)
