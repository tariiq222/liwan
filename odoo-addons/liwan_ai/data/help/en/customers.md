# Customers
pages: customers

## Add a new customer
page: /customers/new
1. Open «Customers» and press «New customer» (needs the customers-manage permission).
2. Enter «Name», «Phone» and «Email».
3. Type the phone with its country code; without one it is read as a number of the default phone country.
4. Pick «Customer type» (individual or company) as allowed by «Customer types» in settings.
5. For a contact under a company pick it in «Belongs to company» (or leave it empty to create a company when companies mode is on), then press «Create».
6. «Extra fields» defined by your company appear on the form.

## Search, archive and export
page: /customers
1. Type in «Search by name, phone or email».
2. In the customer actions choose «Archive» and confirm; restore it from the archived list with «Restore».
3. «Export CSV» exports the current results (needs the «Export customers» permission).

## Customers settings
page: /settings/apps/customers
1. Open «Settings», then «Customers» under «Apps» (edited in the main company with the «Manage customer settings» permission).
2. «Customer sharing»: each branch sees its own customers, or all customers are shared establishment-wide. It cannot change once customers exist.
3. «Customer types»: individuals, companies or both; it shapes the creation form without changing existing customers.
4. «Default phone country» decides how a number typed without a country code is read.
5. «Automatic customer linking» attaches a new WhatsApp contact to the single customer matching its number (off by default).
6. «Customer fields» adds custom fields and options; deleting a field with values deletes those values.
