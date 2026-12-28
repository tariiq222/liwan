import { z } from 'zod'

/** Whether every branch finds the same patient file. The one setting of the whole tenant: written from the root company. */
export const HealthcarePatientSharingSchema = z.enum(['establishment', 'branch'])
export const HealthcareIdentityRequiredSchema = z.enum(['required', 'optional'])
/** Who reads a clinical file besides the capability it needs. */
export const HealthcareRecordVisibilitySchema = z.enum(['care_team', 'specialty', 'company'])
/** Whether a reader without the confidential capability learns that a confidential note exists. */
export const HealthcareConfidentialPresenceSchema = z.enum(['hidden', 'shown'])
export const HealthcareVisitingNotePolicySchema = z.enum(['supervisor_signature', 'account_required'])
export const HealthcareExpiredLicensePolicySchema = z.enum(['warn', 'blocked'])
/** What a new patient file number starts with: A-Z and 0-9 only, as the server's CHECK states. */
export const HEALTHCARE_FILE_NUMBER_PREFIX_PATTERN = /^[A-Z0-9]{1,10}$/

const RangeSchema = z.strictObject({ min: z.number().int(), max: z.number().int() })

export const HealthcareSettingsValuesSchema = z.strictObject({
  patient_sharing: HealthcarePatientSharingSchema,
  file_number_prefix: z.string().regex(HEALTHCARE_FILE_NUMBER_PREFIX_PATTERN),
  identity_required: HealthcareIdentityRequiredSchema,
  record_visibility: HealthcareRecordVisibilitySchema,
  break_glass: z.boolean(),
  confidential_presence: HealthcareConfidentialPresenceSchema,
  walk_in_encounters: z.boolean(),
  finish_requires_signed_note: z.boolean(),
  finish_requires_diagnosis: z.boolean(),
  // 0: the reminder is off.
  unsigned_note_reminder_hours: z.number().int().min(0).max(720),
  visiting_note_policy: HealthcareVisitingNotePolicySchema,
  expired_license_policy: HealthcareExpiredLicensePolicySchema,
  prescription_valid_days: z.number().int().min(1).max(365),
  clinical_retention_years: z.number().int().min(1).max(50),
})

export const HealthcareSettingsOptionsSchema = z.strictObject({
  patient_sharing: z.array(HealthcarePatientSharingSchema),
  identity_required: z.array(HealthcareIdentityRequiredSchema),
  record_visibility: z.array(HealthcareRecordVisibilitySchema),
  confidential_presence: z.array(HealthcareConfidentialPresenceSchema),
  visiting_note_policy: z.array(HealthcareVisitingNotePolicySchema),
  expired_license_policy: z.array(HealthcareExpiredLicensePolicySchema),
  unsigned_note_reminder_hours: RangeSchema,
  prescription_valid_days: RangeSchema,
  clinical_retention_years: RangeSchema,
  file_number_prefix: z.strictObject({ pattern: z.string(), max_length: z.number().int() }),
})

/**
 * `GET`/`PATCH /api/v1/healthcare/settings`: the values of the working company, the stated defaults, the allowed options
 * and the revision (0 while the company never saved its settings).
 */
export const HealthcareSettingsSchema = z.strictObject({
  values: HealthcareSettingsValuesSchema,
  defaults: HealthcareSettingsValuesSchema,
  options: HealthcareSettingsOptionsSchema,
  revision: z.number().int().min(0),
})

/** One PATCH carries the revision the draft was made from and only the settings it changes; a stale revision answers 409. */
export const HealthcareSettingsPatchSchema = z.strictObject({
  revision: z.number().int().min(0),
  values: HealthcareSettingsValuesSchema.partial().refine(values => Object.keys(values).length > 0, {
    message: 'values must be a non-empty object',
  }),
})

export type HealthcareSettingsValues = z.infer<typeof HealthcareSettingsValuesSchema>
export type HealthcareSettings = z.infer<typeof HealthcareSettingsSchema>
export type HealthcareSettingsPatch = z.infer<typeof HealthcareSettingsPatchSchema>
