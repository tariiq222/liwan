# Sales
pages: sales

## Create a quotation
page: /sales/new
1. Open «Sales» and press «New quotation» (needs the quotation-manage permission).
2. In «Quotation details» pick «Customer» and «Salesperson», and set «Valid until» and «Terms and conditions» (leave them empty to use the defaults).
3. In «Lines» press «Add product» and enter «Quantity»; the price comes from the product list, and tax and totals are computed on save.
4. A discount above your allowed limit is refused; ask someone with the permission or lower it.
5. Press «Create quotation».

## Follow up a quotation or order
page: /sales
1. Open «Sales» and filter by «Stage», «Source» or «Mine only».
2. Open the document and press «Send to customer»; the customer answers from the share link, without an account.
3. After the customer accepts, press «Confirm order»; over the credit limit you get a warning or a refusal per the setting, and when goods delivery is on a delivery order is created automatically.
4. Buttons like «Duplicate», «Lock», «Download PDF» and «Change salesperson» appear per the document state and your permissions; an order with delivered goods cannot be cancelled.
5. Online orders («Online order» source) came from another channel: they are read-only here.

## Turn on goods delivery
page: /settings/apps/sales
1. Open «Settings», then «Sales» under «Apps», and go to «Goods delivery» (shown with Inventory; editing needs both sales-settings and inventory-settings rights in the main company).
2. Under «Order delivery» pick «Delivery order» instead of «No delivery». Applies to orders confirmed afterwards; earlier confirmed orders get a delivery only from the order page.
3. Under «Invoicing of new goods» pick «On the quantity ordered» or «On the quantity delivered» (the second needs «Delivery order» and applies to new goods products only).
4. Press «Save changes».
5. Switching back to «No delivery» is refused while any delivery order is open or any goods product is invoiced on the quantity delivered; finish or cancel open deliveries and change those products first.

## Deliver a confirmed order
page: /sales
1. Open the confirmed order in «Sales»; the «Delivery» section shows delivery status, ordered vs. delivered quantities, and «Delivery orders» (visible with stock-read permission).
2. With «Delivery order» on, confirming the order creates its delivery automatically; for an order confirmed earlier or with undelivered goods without a picking, press «Create the delivery» and confirm (needs order-confirm and stock-manage rights, and an unlocked order).
3. Open the delivery order in Inventory, press «Validate», enter the done quantity per line and confirm; if less than demanded is done, a backorder is created for the rest.
4. In Finance credit-limit block mode, validating the delivery is held if the customer is over their limit.
5. Once goods of an order are delivered, the order cannot be cancelled.

## Sales settings
page: /settings/apps/sales
1. Open «Settings», then «Sales» under «Apps» (needs the sales-settings permission in the main company).
2. «Who sees documents» sets whether each salesperson sees «Their own documents» or everyone sees «All documents» of the company.
3. «Quotations» sets default validity, discount limit, terms and customer answer options.
4. «Payment to confirm» asks for online payment before confirming.
5. «Winning an opportunity by order» links confirmed orders to winning CRM opportunities.
6. «Order invoicing» sets down payments and who may invoice a confirmed order (with Finance).
7. «Goods delivery» turns on inventory delivery orders and the default invoicing policy for new goods.
8. «Sector presets» apply several cards at once after a preview.
