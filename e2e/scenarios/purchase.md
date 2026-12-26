# Purchasing (purchase orders)

Pages: `/purchase`, `/purchase/new`, `/purchase/[id]`, `/purchase/[id]/edit`, `/settings/apps/purchase`. Owner: `liwan_purchase`
(rank-4 application, feature `purchase.enabled`; it ships inside the finance tier). An order is a draft until the buyer
confirms it; when the tenant requires approval the buyer sends it to the two-stage approval process first and the order is
frozen while it waits and once approved. Goods are received on the order in one step (a receipt per part, a backorder for
the rest); services are received by quantity. The body of a write carries the vendor, the lines and the header fields; the
record page shows exactly the moves the server returns in `actions`. Personas and status values: [README](README.md).

Persona note: the seed has no Purchasing roles yet. The journey grants the built-in roles through the access API: «موظف
المشتريات» (`purchase_buyer`: read and manage orders), «أمين الاستلام» (`purchase_receiver`: read and receive) and «مدير
المشتريات» (`purchase_manager`: every purchase capability, plus `customers.read` and
`customers.manage`) on `staff1`, `cfo`, `ceo` and `staff2` as the journey says.
`purchase_lead` is a seeded purchase manager of the root; the journey adds it to every branch with the same role.
Vendors are picked through `GET /api/v1/customers/pick`, products through `GET /api/v1/products/pick`.

Approval policy (`liwan.purchase.settings`, tenant scope, written by `purchase.settings.manage` in the working and the root
company): `order_approval` is `off`, `always` or `above_threshold` (with `order_threshold` in the root company currency).
The policy binds the root company and every branch, and each company has its own approval process: changing the mode to one
that needs approval takes `purchase.settings.manage` in all of them (422 `approval_branches_unverified`) and a published
process in each (422 `approval_process_missing`, naming those without one). A read-only branch counts for neither. A branch
created, restored or reopened while the policy is on gets the default process when it has none. The default process has two stages, both decided by holders of `purchase.orders.approve`; the creator and the sender of an
order never review it, and one approver cannot decide two stages of the same order.

## List and filters

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| PUR-01 | Open the purchase list | staff1 | The list shows number, vendor, order date, expected date, state, receipt status and total | `page /purchase` `GET /api/v1/purchase/orders` `cap purchase.orders.read` | planned | The journey lists by vendor reference and state |
| PUR-02 | Filter by state, receipt status and search, open a record and go Back | staff1 | The filters stay in the URL; Back returns to the same filtered page | `page /purchase` `GET /api/v1/purchase/orders` | planned | |
| PUR-03 | A user without a Purchasing capability opens `/purchase` | no_roles | The page is closed; the list route answers 403 `forbidden` | `page /purchase` `cap purchase.orders.read` | planned | |

## Drafts

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| PUR-04 | Create an order from the panel: pick a vendor, a product line with quantity and price, a note | staff1 | The panel opens over the list from a direct link and after a refresh; the new draft shows its lines and total | `page /purchase/new` `POST /api/v1/purchase/orders` `cap purchase.orders.manage` | planned | |
| PUR-05 | Leave the create panel with unsaved lines | staff1 | The page asks before leaving | `page /purchase/new` | planned | |
| PUR-06 | A receiver without the order right opens `/purchase/new` and posts an order | staff2 | The panel shows the forbidden state; the create route answers 403 | `page /purchase/new` `POST /api/v1/purchase/orders` | planned | |
| PUR-07 | Edit a draft: change a quantity, add a line, remove one, change the note | staff1 | The record shows the new lines; a stale revision is a 409 `conflict` | `page /purchase/[id]/edit` `PATCH /api/v1/purchase/orders/<id>` | planned | |
| PUR-08 | Open an order | staff1 | Title is the number, a state tag; lines with amounts and totals; aside with vendor, dates and reference | `page /purchase/[id]` `GET /api/v1/purchase/orders/<id>` | planned | |
| PUR-09 | Download the order PDF in Arabic and in English | staff1 | A bilingual file named after the order; another language is 422 `invalid`; a missing PDF engine is 503 `pdf_unavailable` | `GET /api/v1/purchase/orders/<id>/pdf` | planned | |

## Approval

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| PUR-10 | Confirm a draft while approval is `always` | staff1 | Refused with 422 `approval_required`; the record offers «إرسال للاعتماد» | `POST /api/v1/purchase/orders/<id>/confirm` | planned | |
| PUR-11 | Send the draft for approval | staff1 | The order is `pending_approval` and frozen (editing is 422 `approval_frozen`) | `POST /api/v1/purchase/orders/<id>/submit-approval` | planned | |
| PUR-12 | The creator opens his own pending order | staff1 | Approve and reject are not offered; the routes answer 403 `forbidden` | `POST /api/v1/purchase/orders/<id>/approval/approve` `POST /api/v1/purchase/orders/<id>/approval/reject` `cap purchase.orders.approve` | planned | |
| PUR-13 | The first approver rejects with a comment, the buyer sends it again and withdraws it | cfo, staff1 | The order returns to draft with the rejection and its comment as the last decision; a rejection without a comment is 422 `invalid` | `POST /api/v1/purchase/orders/<id>/approval/reject` `POST /api/v1/purchase/orders/<id>/approval/withdraw` | planned | |
| PUR-14 | The first approver decides stage one and tries stage two | cfo | The order stays `pending_approval`; the second decision by the same person is refused (403) | `POST /api/v1/purchase/orders/<id>/approval/approve` | planned | |
| PUR-15 | A second approver decides the final stage | ceo | The order is `approved`; the buyer may confirm it | `POST /api/v1/purchase/orders/<id>/approval/approve` | planned | |
| PUR-16 | Change an approved order behind the approval and confirm | staff1 | Confirming is refused with 422 `approval_stale` | `POST /api/v1/purchase/orders/<id>/confirm` | planned | Odoo test `test_the_stamp_holds_only_while_the_order_is_what_was_approved` |

## Receiving and cancelling

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| PUR-17 | Confirm the approved order | staff1 | The order is `confirmed` and waits for receipt; stock holds none of it | `POST /api/v1/purchase/orders/<id>/confirm` `cap purchase.orders.manage` | planned | |
| PUR-18 | Receive part of the goods, then the rest | staff2 | The first part leaves the order partly received with a backorder; the second completes it and stock holds the full quantity | `POST /api/v1/purchase/orders/<id>/receive` `cap purchase.receipts.manage` | planned | |
| PUR-19 | Receive more than is left, then with a stale revision | staff2 | 422 `over_receipt` on `lines.0.quantity` with the quantity left; the stale revision is 409 `conflict`; nothing moves | `POST /api/v1/purchase/orders/<id>/receive` | planned | |
| PUR-20 | Cancel a draft | staff1 | The order is `cancelled` and offers no action | `POST /api/v1/purchase/orders/<id>/cancel` | planned | |
| PUR-21 | Cancel an order after goods were received | staff1 | Refused with 422 `already_received` | `POST /api/v1/purchase/orders/<id>/cancel` | planned | |

## Settings

| ID | Scenario | Persona | Expected | Covers | Status | Test / notes |
| --- | --- | --- | --- | --- | --- | --- |
| PUR-22 | Open the Purchasing settings | staff1 | The approval mode, the threshold with its currency, the receipt mode and the approval process status show; `can_manage` is true for a manager | `page /settings/apps/purchase` `GET /api/v1/purchase/settings` `cap purchase.settings.manage` | planned | |
| PUR-23 | Create the default approval process, then again | purchase_lead | Two stages of the approvers, ready; the second request is 409 `conflict` | `POST /api/v1/purchase/settings/approval/default-process` | planned | |
| PUR-24 | Switch approval to `always`, then to `above_threshold` with a threshold | purchase_lead, staff1 for the last refusal | The new policy is saved and gates the next order; a stale revision is 409; a company without a published process is 422 `approval_process_missing` and is named; a manager of some companies only gets 422 `approval_branches_unverified` | `PATCH /api/v1/purchase/settings` | planned | |
| PUR-25 | Read the sector presets and apply one | staff1 | Each preset lists the values it writes and whether the settings already hold them; applying is an ordinary settings write | `GET /api/v1/purchase/settings/presets` `PATCH /api/v1/purchase/settings` | planned | |
| PUR-26 | A buyer without the settings right opens the settings | custom `purchase.orders.read` only | The settings are read-only; the write routes answer 403 | `PATCH /api/v1/purchase/settings` `cap purchase.settings.manage` | planned | |
| PUR-27 | Purchasing feature off | staff1 | The rail entry and the pages are hidden; every purchase route answers 403 `feature_not_included` | `GET /api/v1/purchase/settings` | planned | exclusive phase (feature off) |
