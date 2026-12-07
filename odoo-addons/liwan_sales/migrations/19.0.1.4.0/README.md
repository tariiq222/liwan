# 19.0.1.4.0

New table `liwan_sales_billing_guard`: one row per order, written by the billing plan under the order lock so that a transaction on an older snapshot fails serialization. Rows are created on first use, so Odoo creates the empty table and its ACL row on upgrade and no migration code is needed.
