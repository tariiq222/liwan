The built-in `purchase_manager` role gains `customers.read` and `customers.manage`. It is a `noupdate` record, so
`_liwan_repair_builtin_role_grants` links the two grants when the addon is upgraded; no script is needed and custom roles
are not touched.
