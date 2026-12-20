# Inventory
pages: inventory

## See stock on hand
page: /inventory
1. Open «Inventory» (reading needs the stock-read permission).
2. Type in the product search and pick a «Location», or pick «Negative only» to see negative balances.
3. Columns: «Quantity», «Reserved» and «Available».
4. «Move ledger» lists every stock move, newest first, read-only.

## Create an internal transfer
page: /inventory/pickings/new
1. Open «Transfers and documents» and press «New transfer» (needs the stock-manage permission).
2. In «From and to» pick two different locations and set «Scheduled date».
3. Add products with quantities and press «Create transfer»; it is saved as a draft.
4. From the document press «Confirm», then «Validate», enter the done quantity per line and confirm.
5. When less than demanded is done, a backorder with the rest is created.
6. Receipts and deliveries come from their own applications and are validated from the same page; validating a sales delivery may be held if the customer is over their credit limit in block mode.

## Counts and scrap
page: /inventory/adjustments
1. «Counts» lists applied counts: before, counted and the difference.
2. Press «New count», pick «Counted location», type the actual count per product (zero if none is left) and press «Apply count».
3. In «Scrap» press «New scrap», record «Product», «Location», «Quantity» and «Reason», then press «Scrap stock»; it is done on save.

## Warehouses and locations
page: /inventory/locations
1. «Warehouses» is read-only; their internal locations are managed from «Locations».
2. Press «New location», enter «Name» and pick «Sits under», then press «Create».
3. «Archive» hides a location from pickers and is refused when it holds stock or open moves; «Restore» brings it back.

## Close stock valuation
page: /inventory/valuation
1. Open «Stock valuation» under «Inventory» (available with Finance; reading needs the stock-read and finance-closing-read rights).
2. The page shows «Valuation», «Cost method», «Last closing» and «Closing due».
3. Under «Closing day» pick «Date» (not in the future, before the last closing or in a locked period) and review «Closing entry lines», «Total debit» and «Total credit».
4. Press «Post the closing» and confirm (needs the stock-manage and finance-closing-manage rights; each branch closes only its own books).
5. A posted closing cannot be deleted (the next closing corrects any difference); if stock or cost changed after preview, it refreshes to review again, and after posting you can use «Open the entry in Finance».

## Inventory settings
page: /settings/apps/inventory
1. Open «Settings», then «Inventory» under «Apps» (edited in the main company by a holder of the «Manage Inventory settings» permission).
2. «Negative stock»: «Block» refuses moves that leave a balance below zero; «Allow» performs them and records the negative balance to fix later. You cannot switch to «Block» while negative balances exist.
3. With Finance, «Stock valuation» (also needs finance setup rights in the main company) offers «Periodic» (posted on request from «Stock valuation») or «Real time» (books each validated move; needs «Stock journal», «Stock valuation account» and «Stock variation account»).
4. «Cost method»: «Standard», «Average» or «First in, first out». Changes apply establishment-wide and are refused while stock is held or valued moves sit in an open period without a posted closing.
5. «Sector presets» set the settings together after a preview.
