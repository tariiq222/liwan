# 19.0.1.5.0

Adds `res.partner.liwan_legal_name` (the legal name of a commercial party; Odoo creates the column, existing parties have
none) and the unique index `res_partner_liwan_party_ref_unique` on the external reference (`ref`) of customer parties.

`pre-migrate.py` makes existing data fit the index before Odoo builds it: a whitespace-only `ref` of a party becomes
empty. Parties are then walked by id: one whose `ref` collides with a party already kept (same company, or either
shared) gets `<ref>-<id>` (with a further `-<n>` when that is taken too); one that collides with none keeps its `ref`. Nothing is deleted; each rename is logged.
