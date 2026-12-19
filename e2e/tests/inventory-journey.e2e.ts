import { test } from '@e2e-dev/web';
import { expect } from 'e2e';
import { api, ODOO_ONLY, signInAs, type Json, type PageContext } from '../scratch.ts';

/**
 * The Inventory journey on the scratch Odoo stack (`npm run e2e:odoo`), through the real `/api/v1/inventory` routes:
 * a stock count brings a storable product in, an internal transfer is confirmed, reserved and validated in part
 * (the rest becomes a backorder), an outflow beyond stock is refused while negative stock is blocked and changes
 * nothing, the same outflow succeeds once the setting allows it, blocking again is refused while a negative quantity
 * exists, and a confirmed sale of goods creates no delivery.
 *
 * The seeded personas hold no Inventory, Sales, product or customer capability, so the system administrator grants one
 * of them (staff1; an administrator may not grant itself) the built-in system administrator, inventory manager and
 * sales manager roles first, keeping its assignments. Names carry a timestamp
 * because the database is reused.
 */
const INVENTORY = '/api/v1/inventory';
const KEEPER_LOGIN = 'e2e_staff1';

type Expect = 200 | 201 | 409 | 422;

async function call(browser: PageContext, method: string, path: string, status: Expect, payload?: Json): Promise<Json> {
  const answer = await api(browser, method, path, payload);
  expect([method, path, answer.status, answer.body.code]).toEqual([method, path, status, status < 300 ? undefined : answer.body.code]);
  return answer.body;
}

/** Grant the built-in role ROLE_KEY to LOGIN as the signed-in administrator, keeping every assignment it already holds. */
async function grantRole(browser: PageContext, login: string, roleKey: string) {
  const roles = await call(browser, 'GET', '/api/v1/admin/roles?limit=200', 200);
  const role = (roles.items as Json[]).find(item => item.key === roleKey);
  expect([roleKey, role !== undefined]).toEqual([roleKey, true]);
  const users = await call(browser, 'GET', `/api/v1/admin/users?q=${encodeURIComponent(login)}`, 200);
  const listed = (users.items as Json[]).filter(item => item.login === login);
  expect([login, listed.length]).toEqual([login, 1]);
  const user = await call(browser, 'GET', `/api/v1/admin/users/${listed[0]!.id}`, 200);
  const assignments = user.assignments as Json[];
  if (assignments.some(item => (item.role as Json).key === roleKey)) return;
  const me = await call(browser, 'GET', '/api/v1/me', 200);
  const scope = { kind: 'company', id: (me.company as Json).id as number };
  const kept = assignments.map(item => ({ role_id: (item.role as Json).id as number, scope }));
  await call(browser, 'PATCH', `/api/v1/admin/users/${user.id}/access`, 200, {
    assignments: [...kept, { role_id: role!.id as number, scope }], expected_version: user.version,
  });
}

/** The quantity the stock list holds for PRODUCT_ID at exactly LOCATION_ID, not its children (0 when there is no row). */
async function onHand(browser: PageContext, productId: number, locationId: number): Promise<number> {
  const stock = await call(browser, 'GET', `${INVENTORY}/stock?product_id=${productId}&location_id=${locationId}`, 200);
  const rows = (stock.items as Json[]).filter(row => (row.location as Json).id === locationId);
  return rows.reduce((sum, row) => sum + (row.quantity as number), 0);
}

async function setNegativeStock(browser: PageContext, mode: 'block' | 'allow', status: Expect): Promise<Json> {
  const current = await call(browser, 'GET', `${INVENTORY}/settings`, 200);
  return call(browser, 'PATCH', `${INVENTORY}/settings`, status, { negative_stock: mode, revision: current.revision });
}

test('[J-INV] stock in, a partial transfer, the negative-stock guard and a sale without delivery', { tags: ['journey', 'inventory'], timeout: 900_000, skip: ODOO_ONLY }, async ({ app, screen, browser }) => {
  const stamp = Date.now().toString(36);
  const stage = { app, screen, browser };

  await signInAs('it_admin', stage);
  for (const roleKey of ['system_admin', 'inventory_manager', 'sales_manager']) await grantRole(browser, KEEPER_LOGIN, roleKey);
  await signInAs('staff1', stage);

  // Inventory is on and the guard starts blocking.
  const settings = await call(browser, 'GET', `${INVENTORY}/settings`, 200);
  expect(settings.can_manage).toBe(true);
  if (settings.negative_stock !== 'block') await setNegativeStock(browser, 'block', 200);

  // A storable product: goods that track inventory.
  const product = await call(browser, 'POST', '/api/v1/products', 201, {
    name: `مسمار ${stamp}`, type: 'goods', list_price: 10, track_inventory: true,
  });
  expect(product.track_inventory).toBe(true);
  const productId = product.id as number;

  // The warehouse stock location, and a second internal location under it.
  const warehouses = await call(browser, 'GET', `${INVENTORY}/warehouses`, 200);
  const warehouse = (warehouses.items as Json[])[0]!;
  const stockLocation = (warehouse.stock_location as Json).id as number;
  const shelf = await call(browser, 'POST', `${INVENTORY}/locations`, 200, { name: `رف ${stamp}`, parent_id: stockLocation });
  const shelfId = shelf.id as number;
  expect(shelf.usage).toBe('internal');

  // A stock count brings ten in.
  await call(browser, 'POST', `${INVENTORY}/adjustments`, 200, {
    location_id: stockLocation, note: `جرد ${stamp}`, lines: [{ product_id: productId, count: 10 }],
  });
  expect(await onHand(browser, productId, stockLocation)).toBe(10);

  // An internal transfer of six: create, confirm (which reserves), then validate four of them.
  const created = await call(browser, 'POST', `${INVENTORY}/pickings`, 200, {
    source_location_id: stockLocation, destination_location_id: shelfId, lines: [{ product_id: productId, quantity: 6 }],
  });
  const pickingId = created.id as number;
  // Stock covers the demand, so confirming already reserves it and a further reserve has nothing left to do.
  const reserved = await call(browser, 'POST', `${INVENTORY}/pickings/${pickingId}/confirm`, 200, {});
  expect(((reserved.lines as Json[])[0]!).reserved).toBe(6);
  const reserveAgain = await call(browser, 'POST', `${INVENTORY}/pickings/${pickingId}/reserve`, 422, {});
  expect(reserveAgain.code).toBe('invalid_state');
  const lineId = ((reserved.lines as Json[])[0]!).id as number;
  const validated = await call(browser, 'POST', `${INVENTORY}/pickings/${pickingId}/validate`, 200, {
    lines: [{ line_id: lineId, quantity: 4 }],
  });
  expect(validated.state).toBe('done');
  expect(await onHand(browser, productId, stockLocation)).toBe(6);
  expect(await onHand(browser, productId, shelfId)).toBe(4);
  const open = await call(browser, 'GET', `${INVENTORY}/pickings?kind=internal&limit=200`, 200);
  const siblings = (open.items as Json[]).filter(item => (item.id as number) > pickingId);
  const details = await Promise.all(siblings.map(item => call(browser, 'GET', `${INVENTORY}/pickings/${item.id}`, 200)));
  const backorder = details.find(item => (item.backorder_of as Json | null)?.id === pickingId);
  expect(backorder).toBeDefined();
  expect(((backorder!.lines as Json[])[0]!).demand).toBe(2);

  // Blocking: an outflow of twenty from a location holding six is refused and nothing changes.
  const scrapCountBefore = ((await call(browser, 'GET', `${INVENTORY}/scraps?product_id=${productId}`, 200)).total as number);
  const refused = await call(browser, 'POST', `${INVENTORY}/scraps`, 422, {
    product_id: productId, location_id: stockLocation, quantity: 20, reason: `تالف ${stamp}`,
  });
  expect(refused.code).toBe('negative_stock');
  expect(await onHand(browser, productId, stockLocation)).toBe(6);
  expect(((await call(browser, 'GET', `${INVENTORY}/scraps?product_id=${productId}`, 200)).total as number)).toBe(scrapCountBefore);

  // Allowing: the same outflow succeeds and leaves the location negative.
  await setNegativeStock(browser, 'allow', 200);
  await call(browser, 'POST', `${INVENTORY}/scraps`, 200, {
    product_id: productId, location_id: stockLocation, quantity: 20, reason: `تالف ${stamp}`,
  });
  expect(await onHand(browser, productId, stockLocation)).toBe(-14);
  const negatives = await call(browser, 'GET', `${INVENTORY}/stock?product_id=${productId}&negative=true`, 200);
  expect((negatives.items as Json[]).length).toBeGreaterThan(0);

  // Blocking again is refused while a negative quantity exists, and the setting stays on allow.
  const blockAgain = await setNegativeStock(browser, 'block', 422);
  expect(blockAgain.code).toBe('negative_stock_exists');
  expect((await call(browser, 'GET', `${INVENTORY}/settings`, 200)).negative_stock).toBe('allow');

  // A count that corrects the quantity makes blocking possible again.
  await call(browser, 'POST', `${INVENTORY}/adjustments`, 200, {
    location_id: stockLocation, note: `تصحيح ${stamp}`, lines: [{ product_id: productId, count: 0 }],
  });
  await setNegativeStock(browser, 'block', 200);

  // A confirmed sale of goods creates no delivery.
  const customer = await call(browser, 'POST', '/api/v1/customers', 201, { name: `عميل ${stamp}`, create_new: true });
  const order = await call(browser, 'POST', '/api/v1/sales/orders', 200, {
    customer_id: customer.id, lines: [{ kind: 'product', product_id: productId, quantity: 2 }],
  });
  const confirmed = await call(browser, 'POST', `/api/v1/sales/orders/${order.id}/confirm`, 200, {});
  expect(confirmed.state).toBe('confirmed');
  const deliveries = await call(browser, 'GET', `${INVENTORY}/pickings?q=${encodeURIComponent(confirmed.number as string)}`, 200);
  expect(deliveries.total).toBe(0);
  const outgoing = await call(browser, 'GET', `${INVENTORY}/moves?product_id=${productId}&kind=delivery`, 200);
  expect(outgoing.total).toBe(0);
});
