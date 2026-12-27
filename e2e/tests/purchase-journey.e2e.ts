import { test } from '@e2e-dev/web';
import { expect } from 'e2e';
import { personaLogin } from '../personas.ts';
import { api, ODOO_ONLY, signInAs, type Json, type PageContext } from '../scratch.ts';

/**
 * The Purchasing journey on the scratch Odoo stack (`npm run e2e:odoo`), through the real `/api/v1/purchase` routes:
 * the system administrator creates a storable product, a purchase manager creates a vendor, the purchasing lead, who manages the settings in
 * every company, creates the default two-stage process where one is missing and switches approval to «always» (a
 * manager of the root alone may not), the buyer creates an order, the creator cannot review his own order, a rejection
 * returns it to draft and a withdrawal too, two other approvers decide the two stages (the first cannot decide the
 * second), the buyer confirms, the receiver (who holds no order right) receives in two parts and stock follows, an
 * over-receipt is refused, a received order cannot be cancelled, and a stale revision is a conflict.
 *
 * The seeded personas hold no Purchasing or Inventory capability, so the system administrator grants them built-in
 * roles first (an administrator may not grant itself), keeping their assignments, and creates the product
 * (`products.manage` belongs to the system administrator role). staff1 creates the vendor (the purchase manager role
 * holds `customers.manage`) and buys (and holds the inventory manager role for the stock read), cfo and ceo approve, staff2 receives; purchase_lead joins every
 * branch with the purchase manager role. Names carry a timestamp because the database is reused. The approval setting
 * is put back to what it was.
 */
const PURCHASE = '/api/v1/purchase';
const ORDERS = `${PURCHASE}/orders`;
const GRANTS: [login: string, roleKeys: string[]][] = [
  ['e2e_staff1', ['purchase_manager', 'inventory_manager']],
  ['e2e_cfo', ['purchase_manager']],
  ['e2e_ceo', ['purchase_manager']],
  ['e2e_staff2', ['purchase_receiver']],
];

type Expect = 200 | 201 | 403 | 409 | 422;

async function call(browser: PageContext, method: string, path: string, status: Expect, payload?: Json): Promise<Json> {
  const answer = await api(browser, method, path, payload);
  expect(answer.status === status ? [method, path, answer.status] : [method, path, answer.status, answer.body.code]).toEqual([method, path, status]);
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

/** Add the purchasing lead to every branch as a purchase manager; the database is reused, so it may be a member already. */
async function joinBranches(browser: PageContext) {
  const roles = await call(browser, 'GET', '/api/v1/admin/roles?limit=200', 200);
  const role = (roles.items as Json[]).find(item => item.key === 'purchase_manager')!;
  const branches = await call(browser, 'GET', '/api/v1/admin/memberships/branches?limit=200', 200);
  expect((branches.items as Json[]).length).toBeGreaterThan(0);
  for (const { id, name } of branches.items as Json[]) {
    const joined = await api(browser, 'POST', '/api/v1/admin/memberships', {
      login: personaLogin('purchase_lead'), company_id: id, assignments: [{ role_id: role.id, scope: { kind: 'company', id } }],
    });
    expect([name, joined.status === 201 || joined.body.code === 'already_member']).toEqual([name, true]);
  }
}

/** Work in the company ID for the calls that follow. */
function workIn(browser: PageContext, id: unknown): Promise<Json> {
  return call(browser, 'POST', '/api/v1/me/company', 200, { company_id: id });
}

/** POST ACTION on ORDER echoing its revision: the answered order, or the refusal when STATUS is not 200. */
function act(browser: PageContext, order: Json, action: string, status: Expect, extra: Json = {}): Promise<Json> {
  return call(browser, 'POST', `${ORDERS}/${order.id}/${action}`, status, { revision: order.revision, ...extra });
}

async function readOrder(browser: PageContext, order: Json): Promise<Json> {
  return call(browser, 'GET', `${ORDERS}/${order.id}`, 200);
}

async function patchSettings(browser: PageContext, values: Json): Promise<Json> {
  const current = await call(browser, 'GET', `${PURCHASE}/settings`, 200);
  return call(browser, 'PATCH', `${PURCHASE}/settings`, 200, { ...values, revision: current.revision });
}

/** The quantity the stock list holds for PRODUCT_NAME across every location (stock filters by variant id, while /products returns template id). */
async function onHand(browser: PageContext, productName: string): Promise<number> {
  const stock = await call(browser, 'GET', `/api/v1/inventory/stock?q=${encodeURIComponent(productName)}`, 200);
  return (stock.items as Json[])
    .filter(row => (row.product as Json).name === productName)
    .reduce((sum, row) => sum + (row.quantity as number), 0);
}

test('[J-18] approval by two approvers, a part receipt and the rest, stock follows', { tags: ['journey', 'purchase'], timeout: 900_000, skip: ODOO_ONLY }, async ({ app, screen, browser }) => {
  const stamp = Date.now().toString(36);
  const stage = { app, screen, browser };

  await signInAs('it_admin', stage);
  for (const [login, roleKeys] of GRANTS) for (const roleKey of roleKeys) await grantRole(browser, login, roleKey);
  await joinBranches(browser);
  // The system administrator creates the storable product (products.manage).
  const productName = `ورق ${stamp}`;
  const product = await call(browser, 'POST', '/api/v1/products', 201, {
    name: productName, type: 'goods', list_price: 30, track_inventory: true,
  });
  const productId = product.id as number;

  // The buyer, a purchase manager, creates the vendor (customers.manage).
  await signInAs('staff1', stage);
  const vendor = await call(browser, 'POST', '/api/v1/customers', 201, { name: `مورد ${stamp}`, create_new: true });

  // The lead reads the settings and the sector presets, and gives each company without an approval process the default one.
  await signInAs('purchase_lead', stage);
  const settings = await call(browser, 'GET', `${PURCHASE}/settings`, 200);
  expect(settings.can_manage).toBe(true);
  const previousApproval = settings.order_approval as string;
  const presets = await call(browser, 'GET', `${PURCHASE}/settings/presets`, 200);
  expect(presets.total).toBe((presets.items as Json[]).length);
  const home = ((await call(browser, 'GET', '/api/v1/me', 200)).company as Json).id;
  const missing = ((settings.approval as Json).blocked_companies as Json[]).filter(company => company.reason === 'no_process');
  if (missing.length && previousApproval === 'off') {
    const refused = await call(browser, 'PATCH', `${PURCHASE}/settings`, 422, { order_approval: 'always', revision: settings.revision });
    expect(refused.code).toBe('approval_process_missing');
    expect(((refused.details as Json).companies as Json[]).map(company => company.id)).toEqual(missing.map(company => company.id));
  }
  for (const company of missing) {
    await workIn(browser, company.id);
    const made = await call(browser, 'POST', `${PURCHASE}/settings/approval/default-process`, 200, {});
    expect((made.approval as Json).ready).toBe(true);
  }
  await workIn(browser, home);
  const again = await call(browser, 'POST', `${PURCHASE}/settings/approval/default-process`, 409, {});
  expect(again.code).toBe('conflict');

  // The buyer manages the settings in the root alone: which branches are missing is not his to see, nor approval to switch on.
  if (previousApproval === 'off') {
    await signInAs('staff1', stage);
    const seen = await call(browser, 'GET', `${PURCHASE}/settings`, 200);
    expect((seen.approval as Json).blocked_companies).toBeNull();
    const unverified = await call(browser, 'PATCH', `${PURCHASE}/settings`, 422, { order_approval: 'always', revision: seen.revision });
    expect(unverified.code).toBe('approval_branches_unverified');
    await signInAs('purchase_lead', stage);
  }
  const always = await patchSettings(browser, { order_approval: 'always' });
  expect(always.order_approval).toBe('always');

  try {
    await signInAs('staff1', stage);
    // A draft of ten at 25.
    const draft = await call(browser, 'POST', ORDERS, 200, {
      vendor_id: vendor.id, vendor_reference: `PO-${stamp}`, lines: [{ product_id: productId, quantity: 10, unit_price: 25 }],
    });
    expect(draft.state).toBe('draft');
    expect(draft.amount_total).toBe(250);
    const lineId = ((draft.lines as Json[])[0]!).id as number;

    // The list finds it by the vendor reference; a note is saved on the draft.
    const found = await call(browser, 'GET', `${ORDERS}?q=${encodeURIComponent(`PO-${stamp}`)}&state=draft`, 200);
    expect((found.items as Json[]).map(item => item.id)).toEqual([draft.id]);
    const noted = await call(browser, 'PATCH', `${ORDERS}/${draft.id}`, 200, { revision: draft.revision, note: `ملاحظة ${stamp}` });
    expect(noted.note).toBe(`ملاحظة ${stamp}`);

    // The order's PDF is a file download; a tenant without the PDF engine answers 503 pdf_unavailable.
    const pdf = await api(browser, 'GET', `${ORDERS}/${draft.id}/pdf?lang=en`);
    expect([200, 503]).toContain(pdf.status);
    if (pdf.status === 503) expect(pdf.body.code).toBe('pdf_unavailable');

    // Approval is required: confirming a draft is refused, and the creator cannot review the order he sent.
    const refusedConfirm = await act(browser, noted, 'confirm', 422);
    expect(refusedConfirm.code).toBe('approval_required');
    const sent = await act(browser, noted, 'submit-approval', 200);
    expect(sent.state).toBe('pending_approval');
    await act(browser, sent, 'approval/approve', 403);
    await act(browser, sent, 'approval/reject', 403, { comment: 'لا' });

    // The receiver reads the order but changes nothing about it.
    await signInAs('staff2', stage);
    expect((await readOrder(browser, sent)).state).toBe('pending_approval');
    await act(browser, sent, 'approval/approve', 403);
    await call(browser, 'POST', ORDERS, 403, { vendor_id: vendor.id });

    // The first approver rejects with a comment: the order returns to draft and is sent again, then withdrawn.
    await signInAs('cfo', stage);
    const toDecide = await readOrder(browser, sent);
    expect((toDecide.actions as Json).approve).toBe(true);
    const missingComment = await act(browser, toDecide, 'approval/reject', 422);
    expect(missingComment.code).toBe('invalid');
    const rejected = await act(browser, toDecide, 'approval/reject', 200, { comment: `السعر مرتفع ${stamp}` });
    expect(rejected.state).toBe('draft');
    expect(((rejected.approval as Json).last_decision as Json).decision).toBe('rejected');
    await signInAs('staff1', stage);
    const resent = await act(browser, await readOrder(browser, rejected), 'submit-approval', 200);
    expect(resent.state).toBe('pending_approval');
    const withdrawn = await act(browser, resent, 'approval/withdraw', 200);
    expect(withdrawn.state).toBe('draft');
    const sentAgain = await act(browser, withdrawn, 'submit-approval', 200);

    // Two stages, two different approvers: the first cannot decide the second stage.
    await signInAs('cfo', stage);
    const firstStage = await act(browser, await readOrder(browser, sentAgain), 'approval/approve', 200);
    expect(firstStage.state).toBe('pending_approval');
    const sameApprover = await readOrder(browser, firstStage);
    expect((sameApprover.actions as Json).approve).toBe(false);
    await act(browser, sameApprover, 'approval/approve', 403);
    await signInAs('ceo', stage);
    const approved = await act(browser, await readOrder(browser, firstStage), 'approval/approve', 200);
    expect(approved.state).toBe('approved');

    // The buyer confirms the approved order; stock holds none of it yet.
    await signInAs('staff1', stage);
    const confirmed = await act(browser, await readOrder(browser, approved), 'confirm', 200);
    expect(confirmed.state).toBe('confirmed');
    expect(confirmed.receipt_status).toBe('pending');
    expect(await onHand(browser, productName)).toBe(0);

    // The receiver takes four, then refuses more than is left, then takes the rest.
    await signInAs('staff2', stage);
    const first = await act(browser, await readOrder(browser, confirmed), 'receive', 200, { lines: [{ line_id: lineId, quantity: 4 }] });
    expect(first.receipt_status).toBe('partial');
    expect(((first.lines as Json[])[0]!).received_quantity).toBe(4);
    const over = await act(browser, first, 'receive', 422, { lines: [{ line_id: lineId, quantity: 7 }] });
    expect(over.code).toBe('over_receipt');
    const stale = await call(browser, 'POST', `${ORDERS}/${first.id}/receive`, 409, {
      revision: (first.revision as number) - 1, lines: [{ line_id: lineId, quantity: 1 }],
    });
    expect(stale.code).toBe('conflict');
    const second = await act(browser, first, 'receive', 200, { lines: [{ line_id: lineId, quantity: 6 }] });
    expect(second.receipt_status).toBe('full');
    expect((second.actions as Json).receive).toBe(false);
    expect((second.receipts as Json[]).filter(receipt => receipt.state === 'received').length).toBeGreaterThanOrEqual(2);

    // Stock follows the receipts, and a received order can no longer be cancelled.
    await signInAs('staff1', stage);
    expect(await onHand(browser, productName)).toBe(10);
    const cancelRefused = await act(browser, await readOrder(browser, second), 'cancel', 422);
    expect(cancelRefused.code).toBe('already_received');

    // A second draft is cancelled and stays cancelled.
    const spare = await call(browser, 'POST', ORDERS, 200, { vendor_id: vendor.id, lines: [{ product_id: productId, quantity: 1, unit_price: 25 }] });
    const cancelled = await act(browser, spare, 'cancel', 200);
    expect(cancelled.state).toBe('cancelled');
  } finally {
    await signInAs('purchase_lead', stage);
    await patchSettings(browser, { order_approval: previousApproval });
  }
});
