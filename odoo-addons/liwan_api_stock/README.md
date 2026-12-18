# liwan_api_stock

Every company has exactly one warehouse (rank-5 bridge of `liwan_api` and stock `stock`).

Stock creates a warehouse for the first company of the database only (`stock/data/stock_data.xml`, then
`res.company.create_missing_warehouse`); a company created later has none, and with it no receipt operation type,
so a purchase order in a branch could not be saved. LiwanOS creates companies as root and branch companies through
`res.company.create` (`liwan.entitlement.service._liwan_create_branch`, the SaaS fulfilment in
`liwan.tenant.profile`), so this addon hooks that one call.

- `res.company.create` (this addon's override): after stock has built the company, each new company that has no
  warehouse gets one through stock's own `stock.warehouse.create({'company_id': ...})`. Stock fills the name (the
  company name), the short name (its first five characters; the unique-per-company constraint cannot clash on a new
  company) and the address (the company partner), and builds the locations, the operation types and the routes.
  A company that already has a warehouse, archived or not, is left alone: stock's test-mode creation
  (`modules.module.current_test`) and any later call do not produce a second one.
- `post_init_hook`: the same call on every existing company, archived ones and branches included. The first company
  keeps the warehouse stock gave it, and running the hook again changes nothing.
- `security/stock_capability_groups.xml`: stock adds `base.user_admin` (the vendor support account) to
  `stock.group_stock_manager`; only the superuser keeps it, as `liwan_api_account` does for the accounting groups.

The addon defines no model and carries no route. It makes no elevated call: company creation already runs as the
superuser (`liwan.entitlement.service._liwan_create_branch`, the SaaS fulfilment), and the warehouse is created in
that same environment, so `tools/arch_documented_sudo.json` carries no case for it.
