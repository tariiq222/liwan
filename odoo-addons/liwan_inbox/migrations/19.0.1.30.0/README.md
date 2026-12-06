# 19.0.1.30.0

Three new optional stored fields:

- `liwan.inbox.rule.flow_field_key` and `liwan.inbox.rule.flow_answer_value` (Char, nullable) for branching form automation rules on a specific field answer.
- `liwan.inbox.department.assignment_policy` (Selection, nullable) for an optional per-department override of the company's auto-assignment policy.

Odoo creates all three columns on `-u liwan_inbox` with NULL defaults; existing rows require no data backfill.
