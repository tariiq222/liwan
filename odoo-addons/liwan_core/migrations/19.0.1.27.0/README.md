# 19.0.1.27.0 — a stricter branch scope can be on by default

`liwan.access.branch.strict` gains the required column `enabled`: a row is now the company's explicit choice, on or off, and a scope without a row keeps the default its application declares. A row used to mean "on", and the field default is on: when Odoo adds the column it fills every existing row from that default before it sets `NOT NULL`, so each row keeps its meaning. There is no other data to carry and no migration script.
