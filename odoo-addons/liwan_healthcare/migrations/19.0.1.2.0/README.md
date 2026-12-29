# 19.0.1.2.0

New tables `liwan_healthcare_practitioner_grade` (one list per tenant), `liwan_healthcare_specialty` and
`liwan_healthcare_practitioner` (per company). Odoo's update creates the tables, their constraints and indexes, the ACL
rows and the two company record rules. No earlier data exists for any of them, so no data step is needed.
