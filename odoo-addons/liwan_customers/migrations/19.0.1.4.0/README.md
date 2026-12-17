# 19.0.1.4.0

Schema-only upgrade: adds `res.partner.liwan_non_resident`, the non-resident flag of a commercial party. Odoo creates the
column and existing parties stay unflagged (`false`); residency is never inferred from a country or a tax number, so no
data step is needed.
