# liwan_inventory_sales

Bridge (rank 5, `auto_install` on `liwan_inventory` and `liwan_sales`): whether a confirmed sales order makes its delivery out
of stock, and the settings, the route and the product key that go with it. It defines no model (R3) and depends on no
accounting addon: Sales owns the order, Inventory owns stock and the pickings, and the bridge owns the two settings that join
them. It extends hooks (the Sales settings parsers, wire extras and preset extras, `_liwan_staff_extras`, `_liwan_actions`,
Inventory's `_liwan_delivery_pickings_enabled` and `_liwan_picking_source`, the product extension specs) and stock's
`_get_sale_stock_move` and COGS helpers, `_action_cancel` and the three computes of what is left to bill; it copies none of their methods (R9). It adds no capability and no feature key.

## Modes

Two tenant settings on `liwan.sales.settings`, read and written with the rest of the Sales settings:

| Setting | Values | Default | Meaning |
| --- | --- | --- | --- |
| `delivery_mode` | `none`, `picking` | `none` | `picking`: confirming an order creates its delivery (stock makes one picking per order); an order confirmed before the switch gets it from the explicit route below |
| `goods_invoice_policy_default` | `ordered`, `delivered` | `ordered` | The invoicing policy a goods product takes when it is created or becomes goods; a product that exists keeps its own |

The effective mode is `picking` only while the setting says so and the plan includes `inventory.enabled`; without Inventory it
is `none`, the two keys are left out of the wire shapes (absent means `none` and `ordered`), and a write of either is refused.
The pair `none` with `delivered` is refused (422 `invalid`, `field` `goods_invoice_policy_default`), judged on the values after
the write, so a preset that sets both keys at once is atomic. Presets (`services`, `contracting`: `none`/`ordered`; `trading`,
`import_distribution`: `picking`/`delivered`) never carry the keys to a tenant without Inventory.

Writing either key needs `sales.settings.manage` and `inventory.settings.manage`, in the working company and in the tenant's
root company (403 `forbidden` otherwise). `can_manage_delivery` in the read says whether the caller holds the Inventory half and the plan still lets Inventory be written (false for a retained read-only feature).

| Mode | Confirming an order | Invoicing goods |
| --- | --- | --- |
| `none`, `ordered` | No delivery is made | The quantity ordered |
| `picking`, `ordered` | The delivery is made at confirmation | The quantity ordered |
| `picking`, `delivered` | The delivery is made at confirmation | Only the quantity delivered (`nothing_to_invoice` before the delivery) |

The Inventory hook is answered per line company: `liwan.inventory.settings._liwan_delivery_pickings_enabled(company)` takes the
company of the sale line, never the session company, so an order of the root company confirmed in a branch session follows the
setting too.

## Switch rules

- To `picking`: no data step. Orders confirmed earlier keep no delivery until the explicit request; a line added or raised on a confirmed order afterwards is procured by stock's own hooks.
- To `none`: refused while any `stock.move` of a sale line is not done or cancelled (422 `open_deliveries`; `details.items`
  lists the first 50 the caller reads as `{picking: {id, name}, product: {id, name}}`, `details.hidden` counts the moves in
  branches the caller reads nothing of), and while any goods product is invoiced on delivery (422 `delivered_products_exist`,
  `details.count`, which counts the goods of every branch, archived ones too). Done deliveries survive the switch.
- `goods_invoice_policy_default`: free; it applies from then on to new products.
- Inventory taken out of the plan: new confirmations make no delivery, deliveries already made stay.

## What is left to bill

Stock bills goods of the `delivered` policy by their delivery moves alone. `sale.order.line._liwan_left_to_bill` corrects two
lines that cannot wait for them, for the quantity (`qty_to_invoice`) and both amounts (`untaxed_amount_to_invoice`,
`amount_to_invoice`, and so the customer's credit exposure):

- No delivery was ever made for it and the effective mode is `none` (Inventory left the plan): the ordered quantity less what is invoiced, drafts
  included. The order is billed once.
- Billed ahead of its delivery (the case above once Inventory is back, or goods whose policy changed after the invoice): nothing,
  until the delivery is closed. A delivery closed short then leaves the undelivered quantity to credit.

An order confirmed before the loss with an open delivery keeps it and is billed as it is delivered. A line whose delivery was
cancelled stays with stock too, so nothing undelivered is billed: its order can be cancelled and made again. Any other line
keeps stock's figure, and a line of an order billed elsewhere (`liwan_billed_elsewhere` of Sales) keeps the figure Sales gave it.

## The route

`POST /api/v1/sales/orders/{id}/deliveries` (no body) makes the delivery of an order that has none, or only part of one, and answers the staff order shape. It needs `sales.enabled` and
`inventory.enabled` (write) and, in the order's company, `sales.orders.confirm` and `inventory.stock.manage`; the caller must
act for the order as in every Sales write (the salesperson or a holder of `sales.documents.assign`). The order is locked first
(409 `conflict` while another request holds it), then stock procures the goods lines that have no delivery yet. Errors: 404
(order not read), 403, 422 `order_not_confirmed`, `delivery_off`, `order_locked`, `nothing_to_deliver` (a second call finds
nothing left, so the route is idempotent).

The staff order shape gets `delivery`: `{status, lines, pickings, can_deliver}` with `status` one of `none`, `to_create`,
`waiting`, `partial`, `delivered`. `pickings` is null for a caller without `inventory.stock.read` in the order's company, and
the whole block is null for a quotation, and while the effective mode is `none` and the order has no delivery move. An order
with a done outgoing delivery is not cancelled: its `cancel` action is false, and `_action_cancel` refuses it (403
`transition_forbidden`) on every path, so a cart of the Inbox or a booking cancelled through the payments service is refused too
and nothing is written. Customer returns are not part of this version. An Inventory picking
made for a sale names its order (`kind: 'sale_order'`) without reading the order's Sales fields.

## The product key

While the effective mode is `picking`, the product shapes of `liwan_products` carry `invoice_policy` (`ordered` or `delivered`;
stock's `order` and `delivery`). A new goods product takes the Sales default; a service has none (422 `invalid` for a value on a
service); a service that becomes goods takes the default again (stock would reset it to `order`). Changing the policy of a goods
product is refused (422 `policy_in_use`), in both directions, while any confirmed invoiced line of it, in any company, would bill
otherwise under the other policy. An invoiced line (a draft counts) does not hold the change when it is delivered exactly as
ordered, or when it is billed whole and its delivery is still to come.

## The two elevated reads (R7)

Both are in `tools/arch_documented_sudo.json`, kind `required`, and neither can be replaced by an ACL or a record rule.

- `account.move.line._liwan_ledger_lines` (`self.sudo()`): posting an invoice makes `stock_account` ask the invoice lines for
  their delivery moves, and under `real_time` valuation for the COGS already booked, and `sale_stock` answers by reading
  `sale.order.line` in the poster's environment. Sales shows a salesperson only their own order lines
  (`liwan_sales/security/sales_rules.xml`), and a finance poster who does not see the order would be refused with a 403 when
  posting what another seller sold. A finance-wide grant to read order lines would defeat that visibility. The read is per line,
  not per mode, because a done delivery outlives a switch back to `none` and must still feed the COGS. Only `stock.move` ids,
  lines of the poster's own ledger and numbers leave the elevated records; they are re-browsed in the caller's environment.
- `product.template._liwan_count_billing_lines` (`sudo().search` on `sale.order.line` with a fixed domain): a policy change must
  see the invoiced lines of the product in every branch, which the caller may not read. Only a count leaves.

The switch to `none` counts open deliveries and goods of every branch through Inventory's own elevated count
(`liwan.inventory.settings._liwan_count_everywhere`).

## Tests

`tests/test_sales_modes_<mode>_<policy>.py` run the existing `liwan_sales` and `liwan_sales_finance` suites again as subclasses
under (`none`, `ordered`), (`picking`, `ordered`) and (`picking`, `delivered`): one file per mode, so the CI shards can run them
apart. `tests/sales_modes.py` generates the classes, and `tests/test_sales_modes.py` asserts that each mode has its file and that
none of the classes collects zero tests. Those
suites sell services, so the rerun proves that the modes leave service sales alone; the goods flows and the credit limit at a
real delivery are added beside it. The mode is written in each class's own transaction, so it never reaches another class.
The two races, `TestInvoiceConcurrency` and `TestDeliveryHoldRaces`, are left to their own suite (`EXCLUDED` gives the
reasons). The other test files cover the settings, the switch, the hook per company, the ledger access,
the order delivery, the product key, billing without stock, the refused cancel (Inbox included) and the seams with finance and
valuation (`test_finance_seams.py`, skipped where `liwan_inventory_finance` is not installed).
