/**
 * The demo-company personas of the scratch stack, in the order tools/e2e_seed.py
 * creates them (PERSONAS, ROLE_PERSONAS, BRANCH_PERSONAS). The login is
 * `personaLogin(<key>)`; e2e.config.ts declares each one's credentials from this list so a
 * test asks for `credentials.user('<key>')` and the persona's session in
 * `e2e/tests/personas.setup.e2e.ts` carries the name.
 *
 * Adding a persona means adding it to both this list and tools/e2e_seed.py.
 * The `admin` and `employee` technical accounts are not personas.
 */
export const PERSONA_KEYS = [
  'ceo', 'it_admin', 'hr_manager', 'payroll', 'cfo', 'accountant',
  'auditor', 'pm', 'ops_manager', 'staff1', 'staff2', 'crm_manager', 'crm_agent', 'crm_agent2',
  'users_reader', 'ops_monitor', 'docs_editor', 'fin_reader', 'no_ai', 'payroll_finance', 'no_roles',
  'jeddah_staff', 'dammam_manager',
  // The Customer Inbox roles: without these no seeded account holds any inbox.* capability,
  // so every inbox scenario and its API routes are unreachable (finding 2026-11-07).
  'inbox_manager', 'inbox_supervisor', 'inbox_agent',
  // The personal-tasks capabilities with no project right (TSK-94); seeded last, like the inbox roles.
  'tasks_only',
  // Both the inbox and the CRM capabilities (CRM-140, CRM-141); seeded after the tasks persona.
  'inbox_crm_agent',
  // Channel and CRM settings rights together (CRM-150, CRM-151); seeded after the bridge agent.
  'inbox_crm_admin',
  // Books and pays expense claims and issues custody (hr-expenses journey); seeded after the CRM personas.
  'expense_officer',
  // Manages the purchase settings in the root and in every branch, which it joins in the purchase journey; seeded last.
  'purchase_lead',
] as const;

export type PersonaKey = typeof PERSONA_KEYS[number];

/** Personas that sign in with their email address: the membership routes add an account to a branch by its email only. */
const EMAIL_LOGINS: Partial<Record<PersonaKey, string>> = { purchase_lead: 'purchase_lead@nukhba.example.test' };

/** The login tools/e2e_seed.py gives KEY: `e2e_<key>`, or the email address of a persona in EMAIL_LOGINS. */
export const personaLogin = (key: PersonaKey): string => EMAIL_LOGINS[key] ?? `e2e_${key}`;
