# 19.0.1.23.0 — Bank reconciliation rules (B1)

Schema-only upgrade: adds `liwan_finance_bank_proposal` (initially empty; a reconciliation rule proposed for a statement line, with its state, the deciding user and time, and the rejection reason) and adds `auto_match_scope` (`default='certain_only'`) on `liwan_finance_settings`. Odoo populates the default for existing rows on upgrade; no data migration script is required. The two partial unique indexes of the proposal table (one pending proposal per line, one rejection per line and rule) are created with the table. B1 adds no other stored column: the audit event selection gains values (no column change), and `account.reconcile.model` and `account.bank.statement.line` only gain method overrides.

No stored data changes meaning at upgrade. Two behaviours change for existing data without touching it:

- Odoo's own automatic reconciliation of a statement line at creation is switched off (`_auto_reconcile` returns nothing); reconciliation goes through the Finance routes only. Lines and rules already stored are not rewritten.
- A rule with `trigger='auto_reconcile'` keeps its value at upgrade. It becomes `manual` only when a company later switches `auto_match_scope` to `rules_with_review`, and that switch is recorded in its audit event.
