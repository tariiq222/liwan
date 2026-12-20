# List pagination contract

`/api/v1` list routes use offset paging. Cursor paging is not part of this
contract and must not be introduced on one route without a versioned change.

## Request

| Query | Rule |
| --- | --- |
| `limit` | Optional non-negative integer. On routes that read pagination through `parse_page` (`liwan_api/controllers/common.py:657`), missing and explicit `0` both mean the route default, because Odoo treats `search(limit=0)` as unlimited. |
| `offset` | Optional non-negative integer. Missing means `0`. |
| other query parameters | Route-specific; `parse_page` validates only `limit` and `offset`. |

`liwan_api.controllers.common.parse_page(args, default=50, maximum=200)` is the
shared reader. A route may pass a lower maximum, but it must not pass a higher one without recording why that list cannot use the standard bound.

The documents family is an exception to the `limit=0` rule: its controllers
read pagination through `page_args` in `liwan_document_service/controllers/common.py:42`,
which validates `limit` with `parse_positive_int`. There, `limit=0` (like any
non-positive value) is rejected with 422 `invalid`, and `limit` must be
explicitly positive. The same applies to the documents-family controllers that
import `page_args` (`liwan_documents`, `liwan_hr` employee documents,
`liwan_meetings` meeting workspace).

## Response

```json
{"items": [], "total": 0}
```

`items` is the current page. `total` is the count of records matching the same
domain, not the length of `items`. A page beyond the end is `{items: [], total: N}`,
not `404`.

## Standard bounds and route-specific exceptions

The standard bound is 50 default / 200 maximum (`parse_page` defaults) and
applies to ordinary lists: project updates, milestones, personal stages,
employees, departments, documents, projects, tasks, notifications, meetings,
and the task timeline (200 default, optional `kind=comment\|tracking`).

Route-specific bounds that differ from the standard:

| Bound | Routes |
| --- | --- |
| 100 default, 200 maximum | `/api/v1/tags`, whose datalist page is its own picker default (`liwan_pmo/controllers/tags.py:16`) |
| 20 default, 50 maximum | `/api/v1/people` (user-id picker, `liwan_directory/controllers/people.py:11`), telephony supervision (`liwan_telephony/controllers/telephony_supervision.py:38`) |
| 25 default, 100 maximum | storage listings (`liwan_api/controllers/storage.py:16`) |
| 100 default | payroll bank accounts (`liwan_hr/controllers/payroll/banks.py:23`, standard 200 maximum) |
| 50 default, 100 maximum | PMO charter catalogs (`liwan_pmo/controllers/project_charter_catalogs.py:23`) |
| 50 default, 500 maximum | inbox automation rules (`liwan_inbox/controllers/automation.py:152`, `MAX_RULES = 500`): the list is read whole because the reorder sends every id |
| route-specific | a calendar month (`MAX_MONTH = 2000`, `liwan_meetings/controllers/meetings.py:26`) because it is a bounded date window, not an open list |

`/api/v1/people` returns a user-id picker array, not the `{items, total}`
envelope. That shape is a preserved contract and is not changed by this
standard.

## What this does not do

- It does not change an existing route cap or response shape.
- It does not add cursor pagination.
- It does not make `limit=0` mean "return everything".
