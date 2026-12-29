import type { HealthcareSettingsValues } from '@liwan/contracts'

export type HealthcareSettingName = keyof HealthcareSettingsValues

/** The value cards of the healthcare settings page and the settings each one owns, in reading order. */
export const HEALTHCARE_SETTINGS_SECTIONS = {
  'patient-file': ['patient_sharing', 'file_number_prefix', 'identity_required'],
  confidentiality: ['record_visibility', 'break_glass', 'confidential_presence'],
  encounters: ['walk_in_encounters', 'finish_requires_signed_note', 'finish_requires_diagnosis', 'unsigned_note_reminder_hours'],
  practitioners: ['visiting_note_policy', 'expired_license_policy'],
  prescriptions: ['prescription_valid_days', 'clinical_retention_years'],
} as const satisfies Record<string, readonly HealthcareSettingName[]>

export type HealthcareSettingsSection = keyof typeof HEALTHCARE_SETTINGS_SECTIONS
