# liwan_inventory

The Inventory application (rank 4) over stock Odoo `stock` and `sale_stock`, under `/api/v1/inventory`:
warehouses, locations, stock on hand, moves, transfers (pickings), stock counts (adjustments), scrap,
and the tenant's stock policy. It owns no product definition: products come from `liwan_products`, whose
`track_inventory` key this application extends. Valuation, cost method and periodic stock closing belong to
`liwan_inventory_finance` (auto-installed with `liwan_finance`), and delivering confirmed sales orders out
of stock belongs to `liwan_inventory_sales` (auto-installed with `liwan_sales`).

## What it owns

- The capabilities, capability groups and model ACLs in `security/`, and the two built-in roles in
  `data/inventory_access_permissions.xml`. Company isolation relies on stock's multi-company rules, the
  `liwan_core` branch fence and explicit `company_id` domains in `services/`.
- `liwan.inventory.settings` (one record per tenant database, installed by `data/inventory_settings.xml`),
  the sector preset definitions in `models/inventory_presets.py` (`SECTOR_PRESETS`), and the services of
  `services/` (warehouse, location, stock, picking, adjustment, scrap, refusals).
- `stock.move` extension (`models/stock_move.py`): the negative-stock guard on `_action_done`.
  `tests/test_no_direct_done_write.py` verifies that no Inventory write route targets moves or move lines
  or modifies a finished transfer.
- `sale.order.line._action_launch_stock_rule` (`models/sale_order_line.py`): Inventory ships the engine
  only; confirming a sale creates no delivery unless `liwan.inventory.settings._liwan_delivery_pickings_enabled`
  returns `True` for the line's company (default `False` here, `test_sale_guard.py`). The
  `liwan_inventory_sales` bridge overrides that hook to follow the Sales `delivery_mode` setting.
- The `inventory.enabled` feature in `liwan.feature.registry` (`models/feature_registry.py`, owner
  `liwan_inventory`) and its `liwan_inventory` module definition; every route below checks the feature.
- The contracts of `packages/contracts/src/inventory` (warehouses, locations, stock, moves, pickings,
  adjustments, scraps, settings, errors, plus `finance.ts` for `liwan_inventory_finance`) and the web
  pages of `apps/web/app/pages/inventory` (including `valuation.vue` for `liwan_inventory_finance`) and
  `apps/web/app/pages/settings/apps/inventory`.

## Capabilities and roles

| Capability | Keeper | Manager |
| --- | --- | --- |
| `inventory.stock.read` | yes | yes |
| `inventory.stock.manage` | yes | yes |
| `inventory.settings.manage` | | yes |

The two roles are `liwan_inventory.role_inventory_keeper` (`inventory_keeper`, «أمين المستودع») and
`role_inventory_manager` (`inventory_manager`, «مدير المخزون»). All three keys may be granted to a custom
role. The settings bind the whole tenant (`_liwan_scope = 'tenant'`), so changing them needs
`inventory.settings.manage` in the working company and in the root company; a branch manager only reads.

## Settings

`negative_stock` (`allow` or `block`; default `block`): whether a stock move may take a storable product
below zero. Turning `allow` into `block` is refused with 422 `negative_stock_exists` while any storable
product holds a negative quantity (the first 50 visible to the caller are listed in `details.items`, and
other branches' count is returned in `details.hidden`), and a refused write changes nothing. `revision`
refuses a write based on a stale read (409 `conflict`). Changed only by `inventory.settings.manage`.

`GET /settings/presets` answers the sector presets: named bundles of values a holder of
`inventory.settings.manage` applies with an ordinary `PATCH /settings` (data, never logic, and no customer
name or type, R6). A bridge adds its own values through `_liwan_preset_extras`.

Two settings live on or beside Inventory through the bridges:

- Valuation settings (`liwan_inventory_finance`): `valuation` (`periodic` or `real_time`) and `cost_method`
  (`standard`, `average` or `fifo`) are owned by `liwan_inventory_finance`, stored on the root company's
  `inventory_valuation` and `cost_method` fields (propagated to branches and product categories) and exposed
  on `GET`/`PATCH /api/v1/inventory/settings` (plus `can_manage_valuation` and preset extras) while
  `inventory.enabled` and `finance.enabled` are both on. Writing either key requires both
  `inventory.settings.manage` and `finance.setup.manage` in the working company and the root company.
- Sales delivery settings (`liwan_inventory_sales`): `delivery_mode` (`none` or `picking`) and
  `goods_invoice_policy_default` (`ordered` or `delivered`) live on `liwan.sales.settings`
  (`/api/v1/sales/settings`), not on `liwan.inventory.settings`, and require `sales.settings.manage` and
  `inventory.settings.manage` in the working company and the root company.

## Routes

Every route is `type='json2'`, `auth='user'`, gated by `inventory.enabled` and by the capability shown;
reads are `readonly=True`; lists are `{items, total}` envelopes.

| Method and path | Capability |
| --- | --- |
| `GET /api/v1/inventory/warehouses`, `GET /warehouses/{id}` | `inventory.stock.read` |
| `GET /api/v1/inventory/locations`, `GET /locations/{id}` | `inventory.stock.read` |
| `POST /api/v1/inventory/locations`, `PATCH /locations/{id}`, `POST /locations/{id}/archive`, `/restore` | `inventory.stock.manage` |
| `GET /api/v1/inventory/products/pick` (`q`, `limit`, `offset`; active storable `product.product` variants of the working company or shared, `{id, name}` only) | `inventory.stock.manage` |
| `GET /api/v1/inventory/stock` (`location_id`, `q`, …), `GET /stock/products/{id}` | `inventory.stock.read` |
| `GET /api/v1/inventory/moves` | `inventory.stock.read` |
| `GET /api/v1/inventory/pickings`, `GET /pickings/{id}`, `POST /pickings`, `PATCH /pickings/{id}` | read / `inventory.stock.manage` |
| `POST /api/v1/inventory/pickings/{id}/confirm`, `/reserve`, `/cancel`, `/validate` | `inventory.stock.manage` |
| `GET`, `POST /api/v1/inventory/adjustments` | read / `inventory.stock.manage` |
| `GET`, `POST /api/v1/inventory/scraps` | read / `inventory.stock.manage` |
| `GET`, `PATCH /api/v1/inventory/settings` | `GET` `inventory.stock.read` or `inventory.settings.manage` / `PATCH` `inventory.settings.manage` (plus `finance.setup.manage` for `valuation` or `cost_method` via `liwan_inventory_finance`) |
| `GET /api/v1/inventory/settings/presets` | `inventory.settings.manage` |
| `GET /api/v1/inventory/valuation` (`liwan_inventory_finance`) | `inventory.stock.read` and `finance.closing.read` (`inventory.enabled` and `finance.enabled`) |
| `GET /api/v1/inventory/valuation/closing-preview` (`liwan_inventory_finance`) | `inventory.stock.read` and `finance.closing.read` (`inventory.enabled` and `finance.enabled`) |
| `POST /api/v1/inventory/valuation/closing` (`liwan_inventory_finance`) | `inventory.stock.manage` and `finance.closing.manage` (`inventory.enabled` and `finance.enabled`) |

`liwan_inventory_sales` also adds `POST /api/v1/sales/orders/{id}/deliveries` under Sales (requires
`sales.enabled`, `inventory.enabled`, `sales.orders.confirm` and `inventory.stock.manage`).

## Tests

`tests/` runs against the shared `LiwanApiCase` (`tests/common.py`, fixtures in `tests/stock_support.py`):
routes and gates (`test_inventory_gates*.py`, `test_ai_agent.py`), warehouses, locations, moves, pickings,
adjustments, scraps, settings and presets, the stock reads, product tracking (`test_product_key.py`),
access composition and tenant export, the negative-stock guard (`test_negative_stock_guard.py`), the sale
delivery guard (`test_sale_guard.py`) and the finished-transfer write guard (`test_no_direct_done_write.py`).

## Dependencies

`liwan_api` (the shared `api_handler`, `ApiError`, `LiwanApiCase`), `liwan_products` (the one product
definition), and the stock Odoo modules `stock` and `sale_stock` (the delivery rule, switched off until
`liwan_inventory_sales` enables it through Sales settings). It depends on no other application (R3);
bridges hold the links (`liwan_inventory_finance` with `liwan_finance`, `liwan_inventory_sales` with
`liwan_sales`).
