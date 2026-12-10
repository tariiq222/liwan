import { z } from 'zod'
import { TelephonyCollectionSchema, TelephonyIdSchema, TelephonyRefSchema } from './shared'

/** The extension digits a browser registers with, for example 1001. */
export const TelephonyExtensionNumberSchema = z.string().regex(/^\d{2,10}$/)

/** An extension as other shapes name it: a destination, a queue member or an agent. */
export const TelephonyExtensionRefSchema = z.strictObject({
  id: TelephonyIdSchema,
  number: TelephonyExtensionNumberSchema,
  userName: z.string().min(1).nullable(),
})

/**
 * One softphone extension. A SIP password never travels on the wire: the session route hands it to the browser and
 * Asterisk keeps it, so the contract has no field for it on purpose.
 */
export const TelephonyExtensionSchema = z.strictObject({
  id: TelephonyIdSchema,
  number: TelephonyExtensionNumberSchema,
  user: TelephonyRefSchema.nullable(),
  active: z.boolean(),
})

export const TelephonyExtensionListSchema = TelephonyCollectionSchema(TelephonyExtensionSchema)

export type TelephonyExtensionRef = z.infer<typeof TelephonyExtensionRefSchema>
export type TelephonyExtension = z.infer<typeof TelephonyExtensionSchema>
export type TelephonyExtensionList = z.infer<typeof TelephonyExtensionListSchema>
