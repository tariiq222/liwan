import { z } from 'zod'
import { PersonRefSchema } from '../common/person'

export const HealthcarePractitionerKindSchema = z.enum([
  'physician', 'dentist', 'psychologist', 'social_worker', 'nurse', 'therapist', 'pharmacist', 'technician',
])

const Id = z.number().int().positive()

/** The wire shape of a specialty and of a practitioner grade. */
const entryShape = { id: Id, name: z.string(), sequence: z.number().int(), active: z.boolean() }
const entryBodyShape = { name: z.string().trim().min(1).max(80), sequence: z.number().int().min(0).max(9999) }
const EntryCreateSchema = z.strictObject({ ...entryBodyShape, sequence: entryBodyShape.sequence.optional() })
const EntryPatchSchema = z.strictObject(entryBodyShape).partial()

/** `GET`/`POST /api/v1/healthcare/specialties`: the list of the working company. */
export const HealthcareSpecialtySchema = z.strictObject(entryShape)
export const HealthcareSpecialtyListSchema = z.strictObject({ items: z.array(HealthcareSpecialtySchema), total: z.number().int().min(0) })
export const HealthcareSpecialtyCreateSchema = EntryCreateSchema
export const HealthcareSpecialtyPatchSchema = EntryPatchSchema

/** `GET`/`POST /api/v1/healthcare/practitioner-grades`: the list of the tenant, written from the root company. */
export const HealthcarePractitionerGradeSchema = z.strictObject(entryShape)
export const HealthcarePractitionerGradeListSchema = z.strictObject({
  items: z.array(HealthcarePractitionerGradeSchema),
  total: z.number().int().min(0),
})
export const HealthcarePractitionerGradeCreateSchema = EntryCreateSchema
export const HealthcarePractitionerGradePatchSchema = EntryPatchSchema

/** A specialty, grade or practitioner as another record shows it, archived or not. */
const LinkSchema = z.strictObject({ id: Id, name: z.string(), active: z.boolean() })

/** `GET`/`POST /api/v1/healthcare/practitioners`: `license_expired` is judged on the day of the company. */
export const HealthcarePractitionerSchema = z.strictObject({
  id: Id,
  name: z.string(),
  user: PersonRefSchema.nullable(),
  kind: HealthcarePractitionerKindSchema,
  specialty: LinkSchema.nullable(),
  grade: LinkSchema.nullable(),
  supervisor: LinkSchema.nullable(),
  license_number: z.string().nullable(),
  license_expires_on: z.iso.date().nullable(),
  license_expired: z.boolean(),
  active: z.boolean(),
})
export const HealthcarePractitionerListSchema = z.strictObject({
  items: z.array(HealthcarePractitionerSchema),
  total: z.number().int().min(0),
})

// null clears a field.
const practitionerBodyShape = {
  user_id: Id.nullable(),
  name: z.string().trim().min(1).max(120).nullable(),
  kind: HealthcarePractitionerKindSchema,
  specialty_id: Id.nullable(),
  grade_id: Id.nullable(),
  supervisor_id: Id.nullable(),
  license_number: z.string().trim().max(64).nullable(),
  license_expires_on: z.iso.date().nullable(),
}

/** A new practitioner has either an account (`user_id`) or a name of its own. */
export const HealthcarePractitionerCreateSchema = z.strictObject(practitionerBodyShape)
  .partial()
  .required({ kind: true })
  .refine(body => Boolean(body.user_id) !== Boolean(body.name), {
    message: 'a practitioner has either an account or a name of its own',
    path: ['user_id'],
  })
/** Switching between an account and a name sends both fields in one PATCH. */
export const HealthcarePractitionerPatchSchema = z.strictObject(practitionerBodyShape).partial()

/** `details` of the 409 `conflict` of an account that already has a practitioner, archived or not. */
export const HealthcarePractitionerConflictDetailsSchema = z.strictObject({ practitioner: LinkSchema })

export type HealthcarePractitionerKind = z.infer<typeof HealthcarePractitionerKindSchema>
export type HealthcareSpecialty = z.infer<typeof HealthcareSpecialtySchema>
export type HealthcareSpecialtyList = z.infer<typeof HealthcareSpecialtyListSchema>
export type HealthcareSpecialtyCreate = z.infer<typeof HealthcareSpecialtyCreateSchema>
export type HealthcareSpecialtyPatch = z.infer<typeof HealthcareSpecialtyPatchSchema>
export type HealthcarePractitionerGrade = z.infer<typeof HealthcarePractitionerGradeSchema>
export type HealthcarePractitionerGradeList = z.infer<typeof HealthcarePractitionerGradeListSchema>
export type HealthcarePractitionerGradeCreate = z.infer<typeof HealthcarePractitionerGradeCreateSchema>
export type HealthcarePractitionerGradePatch = z.infer<typeof HealthcarePractitionerGradePatchSchema>
export type HealthcarePractitioner = z.infer<typeof HealthcarePractitionerSchema>
export type HealthcarePractitionerList = z.infer<typeof HealthcarePractitionerListSchema>
export type HealthcarePractitionerCreate = z.infer<typeof HealthcarePractitionerCreateSchema>
export type HealthcarePractitionerPatch = z.infer<typeof HealthcarePractitionerPatchSchema>
export type HealthcarePractitionerConflictDetails = z.infer<typeof HealthcarePractitionerConflictDetailsSchema>
