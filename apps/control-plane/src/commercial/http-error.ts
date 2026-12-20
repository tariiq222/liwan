/** A refusal an HTTP route answers: its code, its status and the field it is about. */
export class CommercialHttpError extends Error {
  /** `detail` carries the facts a refusal needs the caller to act on (for example the time from which a refused action is possible), as strings. */
  constructor(public code: string, public status: number, public field?: string, public detail: Record<string, string> = {}) { super(code) }
}
