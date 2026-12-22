import { z } from 'zod'

/**
 * POST body that begins saving a card. `consent` is the literal `true`: the payer agreed that the merchant may
 * charge the saved card later. The document's access token authenticates it, like the pay routes.
 */
export const CardSetupStartSchema = z.object({
  access_token: z.string().min(1).max(128),
  provider_id: z.number().int().positive(),
  consent: z.literal(true),
}).strict()

/**
 * What the browser sends the gateway with the card (card data goes to the gateway only, never to LiwanOS):
 * `publishable_key` identifies the merchant, `callback_url` is where the bank check returns, and `metadata`
 * is sent as the gateway token's metadata. `state` is the signed value `finish` needs back.
 */
export const CardSetupSchema = z.object({
  provider_id: z.number().int().positive(),
  publishable_key: z.string().min(1),
  callback_url: z.string().url(),
  state: z.string().min(1).max(256),
  metadata: z.object({ liwan_setup: z.string().min(1).max(256) }).strict(),
}).strict()

/** POST body that finishes saving the card the gateway made active for this setup. */
export const CardFinishSchema = z.object({
  access_token: z.string().min(1).max(128),
  provider_id: z.number().int().positive(),
  state: z.string().min(1).max(256),
  token_id: z.string().min(1).max(128),
}).strict()

/** A saved card as the payer sees it: never the gateway's token id, only the last four digits. */
export const SavedCardSchema = z.object({
  id: z.number().int().positive(),
  brand: z.string().min(1),
  last_four: z.string().regex(/^\d{4}$/),
}).strict()

export const CardFinishAnswerSchema = z.object({
  card: SavedCardSchema,
}).strict()

export type CardSetupStart = z.infer<typeof CardSetupStartSchema>
export type CardSetup = z.infer<typeof CardSetupSchema>
export type CardFinish = z.infer<typeof CardFinishSchema>
export type SavedCard = z.infer<typeof SavedCardSchema>
export type CardFinishAnswer = z.infer<typeof CardFinishAnswerSchema>
