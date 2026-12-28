# 19.0.1.1.0

New tables `liwan_healthcare_settings` (one row per company, created by its first save) and
`liwan_healthcare_tenant_settings` (one row per tenant, created by `data/healthcare_settings.xml`). Odoo's update creates
both tables, the ACL rows, the company record rule and the tenant row with its default. No earlier healthcare data exists,
so no data step is needed.
