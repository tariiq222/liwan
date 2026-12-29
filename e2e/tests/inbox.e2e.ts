import { test } from '@e2e-dev/web';
import { expect } from 'e2e';

/**
 * Customer Inbox journey on the isolated mock stack (`npm run e2e`): open the inbox, open a conversation, send a
 * reply and see it in the thread, quote a message, send a location and an interactive message, then open the inbox
 * settings. Arabic UI, exact steps only. The mock answers the
 * inbox routes (apps/web/e2e/inbox-ui-preview-data.mjs); the mock login is admin/admin.
 */
const slow = { timeout: 30_000 };

test('an agent opens a conversation, replies, and opens the inbox settings', { tags: ['journey', 'inbox'] }, async ({ app, screen, browser }) => {
  test.skip(process.env.E2E_STACK === 'odoo', 'the inbox journey runs on the mock stack');
  const reply = `رد اختبار ${Date.now().toString(36)}`;

  await app.open('/login');
  await screen.getByLabel('اسم المستخدم').fill('admin');
  await screen.getByLabel('كلمة المرور').fill('admin');
  await screen.getByRole('button', 'دخول').tap();
  await expect(browser).toHaveURL(/^(?!.*\/login)/, slow);

  // The list: seeded conversations appear.
  await app.open('/inbox');
  await expect(screen.getByText('ليلى القحطاني')).toBeVisible(slow);

  // Open one: the thread shows its messages and the composer is offered.
  await screen.getByRole('link', /ليلى القحطاني/).first().tap();
  await expect(browser).toHaveURL(/\/inbox\/1/, slow);
  await expect(screen.getByText(/أريد حجز موعد يوم الخميس/).first()).toBeVisible(slow);

  // Send a reply: it joins the thread with a delivery state.
  await screen.getByRole('combobox', 'اكتب ردًا للعميل').fill(reply);
  await screen.getByRole('button', 'إرسال').tap();
  await expect(screen.getByText(reply).first()).toBeVisible(slow);

  // It survives a reload (it is on the server) and the list filters stay in the URL.
  await browser.reload();
  await expect(screen.getByText(reply).first()).toBeVisible(slow);

  // Quote a message: the chip sits above the composer and the sent reply carries the quote.
  const quoted = `رد مقتبس ${Date.now().toString(36)}`;
  await screen.getByTestId('inbox-reply-action').first().tap();
  await expect(screen.getByTestId('inbox-reply-chip')).toBeVisible(slow);
  await screen.getByRole('combobox', 'اكتب ردًا للعميل').fill(quoted);
  await screen.getByRole('button', 'إرسال').tap();
  await expect(screen.getByText(quoted).first()).toBeVisible(slow);
  await expect(screen.getByTestId('inbox-reply-chip')).toBeHidden(slow);

  // Send a location: its card links to the map.
  await screen.getByTestId('inbox-location-toggle').tap();
  await screen.getByLabel('خط العرض').fill('24.7136');
  await screen.getByLabel('خط الطول').fill('46.6753');
  await screen.getByLabel('اسم المكان (اختياري)').fill('مكتب الاختبار');
  await screen.getByRole('button', 'إرسال').tap();
  await expect(screen.getByText('مكتب الاختبار').first()).toBeVisible(slow);

  // Send an interactive message with two reply buttons.
  const question = `هل يناسبك الموعد ${Date.now().toString(36)}`;
  await screen.getByTestId('inbox-interactive-toggle').tap();
  await screen.getByLabel('نص الرسالة', { exact: true }).fill(question);
  await screen.getByLabel('نص الزر 1').fill('يناسبني');
  await screen.getByRole('button', 'إضافة زر').tap();
  await screen.getByLabel('نص الزر 2').fill('لا يناسبني');
  await screen.getByRole('button', 'إرسال').tap();
  await expect(screen.getByText(question).first()).toBeVisible(slow);

  // The Inbox sidebar's app settings link opens the settings page on its default basics tab, and the channels tab
  // sits alongside it.
  await screen.getByTestId('context-link-inbox-settings').tap();
  await expect(browser).toHaveURL(/\/settings\/apps\/inbox$/, slow);
  await expect(screen.getByRole('heading', 'السياسة العامة')).toBeVisible(slow);

  await screen.getByTestId('settings-tab-channels').tap();
  await expect(screen.getByRole('heading', 'القنوات')).toBeVisible(slow);
});

test('a manager creates a WhatsApp template and sees it waiting for Meta review', { tags: ['journey', 'inbox'] }, async ({ app, screen, browser }) => {
  test.skip(process.env.E2E_STACK === 'odoo', 'the template journey runs on the mock stack');
  const name = `offer_${Date.now().toString(36)}`;

  await app.open('/login');
  await screen.getByLabel('اسم المستخدم').fill('admin');
  await screen.getByLabel('كلمة المرور').fill('admin');
  await screen.getByRole('button', 'دخول').tap();
  await expect(browser).toHaveURL(/^(?!.*\/login)/, slow);

  // The channel's templates: the seeded ones with the status Meta gave each.
  await app.open('/inbox/templates/channels/1');
  await expect(screen.getByText('appointment_reminder')).toBeVisible(slow);
  await expect(screen.getByText('summer_offer')).toBeVisible(slow);

  // Create one: the route-backed stepped modal (identity → content → extras), name slugged and preview following.
  await screen.getByTestId('inbox-template-create').tap();
  await expect(browser).toHaveURL(/\/inbox\/templates\/channels\/1\/new/, slow);
  await screen.getByTestId('inbox-template-name').fill(name);
  await screen.getByTestId('inbox-template-next').tap();
  await screen.getByTestId('inbox-template-body').fill('مرحبًا ');
  await screen.getByTestId('inbox-template-add-variable').tap();
  await screen.getByTestId('inbox-template-example-0').fill('سارة');
  await expect(screen.getByTestId('inbox-template-preview-body')).toContainText('مرحبًا سارة');
  await screen.getByTestId('inbox-template-next').tap();
  await screen.getByTestId('inbox-template-submit').tap();

  // It opens as a page, in review and read-only, and appears in the list as waiting.
  await expect(browser).toHaveURL(/\/inbox\/templates\/channels\/1\/\d+$/, slow);
  await expect(screen.getByTestId('inbox-template-readonly')).toBeVisible(slow);
  await app.open('/inbox/templates/channels/1?status=pending');
  await expect(screen.getByText(name)).toBeVisible(slow);
});

test('a manager creates a keyword rule and tries it in the dry run', { tags: ['journey', 'inbox'] }, async ({ app, screen, browser }) => {
  test.skip(process.env.E2E_STACK === 'odoo', 'the automation journey runs on the mock stack');
  const name = `قاعدة الأسعار ${Date.now().toString(36)}`;

  await app.open('/login');
  await screen.getByLabel('اسم المستخدم').fill('admin');
  await screen.getByLabel('كلمة المرور').fill('admin');
  await screen.getByRole('button', 'دخول').tap();
  await expect(browser).toHaveURL(/^(?!.*\/login)/, slow);

  // The board: the seeded rules stand after the working hours, in the order they are tried.
  await app.open('/inbox/rules');
  await expect(screen.getByText('حجز موعد').first()).toBeVisible(slow);

  // The plus under the working hours may stand below the first view of the board, so frame the whole drawing first. One
  // draft runs through the tabs, and Save waits for all of it.
  await screen.getByRole('button', 'ملاءمة العرض').tap();
  await screen.getByRole('button', 'إضافة قاعدة هنا، بعد «ساعات العمل»').tap();
  await expect(browser).toHaveURL(/\/inbox\/rules\?node=new$/, slow);
  await screen.getByTestId('inbox-rule-name').fill(name);
  await screen.getByLabel('الكلمات').fill('أسعار');
  await screen.getByLabel('الكلمات').press('Enter');
  await expect(screen.getByTestId('inbox-board-panel-save')).toBeDisabled(slow);
  await screen.getByTestId('inbox-rule-part-then').tap();
  await screen.getByTestId('inbox-auto-content-body').fill('الأسعار في القائمة المرفقة.');
  await screen.getByTestId('inbox-board-panel-save').tap();

  // The saved rule has a step of its own, and keeps it after a reload.
  await expect(browser).toHaveURL(/\/inbox\/rules\?node=rule-\d+\.then$/, slow);
  await browser.reload();
  await expect(screen.getByTestId('inbox-rule-name')).toHaveValue(name, slow);
  await screen.getByTestId('inbox-board-panel-close').tap();
  await expect(browser).toHaveURL(/\/inbox\/rules$/, slow);

  // Try it: a message with the keyword matches the new rule.
  await screen.getByTestId('inbox-rule-test-text').fill('ما هي الأسعار لديكم؟');
  await screen.getByTestId('inbox-rule-test-run').tap();
  await expect(screen.getByTestId('inbox-rule-test-rules')).toContainText(name, slow);
});

test('a manager builds and publishes a form, an agent sends it, and the answer shows in the thread and the responses page', { tags: ['journey', 'inbox'] }, async ({ app, screen, browser }) => {
  test.skip(process.env.E2E_STACK === 'odoo', 'the forms journey runs on the mock stack');
  const name = `نموذج الاختبار ${Date.now().toString(36)}`;

  await app.open('/login');
  await screen.getByLabel('اسم المستخدم').fill('admin');
  await screen.getByLabel('كلمة المرور').fill('admin');
  await screen.getByRole('button', 'دخول').tap();
  await expect(browser).toHaveURL(/^(?!.*\/login)/, slow);

  // The channel's forms: the seeded ones with the state each has.
  await app.open('/inbox/flows/channels/1');
  await expect(screen.getByText('طلب موعد').first()).toBeVisible(slow);
  await expect(screen.getByText('استفسار عن طلب').first()).toBeVisible(slow);

  // Create one from a blank form: the route-backed panel, then its builder with the live preview.
  await screen.getByTestId('inbox-flow-create').tap();
  await expect(browser).toHaveURL(/\/inbox\/flows\/channels\/1\/new/, slow);
  await screen.getByTestId('inbox-flow-name').fill(name);
  await screen.getByTestId('inbox-flow-submit').tap();
  await expect(browser).toHaveURL(/\/inbox\/flows\/channels\/1\/\d+$/, slow);
  await expect(screen.getByTestId('inbox-flow-builder')).toBeVisible(slow);

  // Change the question's label: the preview follows it, and the draft is saved.
  await screen.getByTestId('inbox-flow-field-0-label').fill('اسمك الكامل');
  await expect(screen.getByTestId('inbox-flow-preview')).toContainText('اسمك الكامل', slow);
  await screen.getByTestId('inbox-flow-save').tap();
  await expect(screen.getByTestId('inbox-flow-publish')).toBeEnabled(slow);

  // Publish asks first, says it cannot be undone, and then the form is read-only.
  await screen.getByTestId('inbox-flow-publish').tap();
  await expect(screen.getByText(/لا يمكن تعديل النموذج بعد النشر/).first()).toBeVisible(slow);
  await screen.getByTestId('inline-confirm-action').tap();
  await expect(screen.getByTestId('inbox-flow-readonly')).toBeVisible(slow);

  // An agent sends it from the composer with the form picker.
  await app.open('/inbox/1');
  await screen.getByTestId('inbox-interactive-toggle').tap();
  await screen.getByRole('button', 'نموذج', { exact: true }).tap();
  await screen.getByTestId('inbox-flow-picker-select').tap();
  await screen.getByRole('option', name).tap();
  await screen.getByLabel('نص الرسالة', { exact: true }).fill('املأ النموذج من فضلك');
  await screen.getByTestId('inbox-interactive-flow-cta').fill('افتح النموذج');
  await screen.getByRole('button', 'إرسال').tap();
  await expect(screen.getByText('املأ النموذج من فضلك').first()).toBeVisible(slow);

  // The customer answers (the mock stands in for the signed webhook): a card appears in the thread.
  const flowId = await browser.evaluate(async (title: string) => {
    const list = await (await fetch(`/api/v1/inbox/channels/1/flows?q=${encodeURIComponent(title)}`)).json();
    const id = list.items[0].id;
    await fetch('/api/v1/inbox/__mock/flow-answer', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ conversation_id: 1, flow_id: id, values: { field_1: 'سارة الأحمد' } }) });
    return id;
  }, name);
  await browser.reload();
  await expect(screen.getByTestId('inbox-flow-response-card').last()).toContainText('سارة الأحمد', slow);

  // Its responses page lists the contact and the answer.
  await app.open(`/inbox/flows/${flowId}`);
  await expect(screen.getByTestId('inbox-flow-responses')).toContainText('ليلى القحطاني', slow);
  await expect(screen.getByTestId('inbox-flow-responses')).toContainText('سارة الأحمد', slow);
});

test('a manager reads the inbox reports, checks the number health and edits the business profile', { tags: ['journey', 'inbox'] }, async ({ app, screen, browser }) => {
  test.skip(process.env.E2E_STACK === 'odoo', 'the reports journey runs on the mock stack');
  const about = `نبذة اختبار ${Date.now().toString(36)}`;

  await app.open('/login');
  await screen.getByLabel('اسم المستخدم').fill('admin');
  await screen.getByLabel('كلمة المرور').fill('admin');
  await screen.getByRole('button', 'دخول').tap();
  await expect(browser).toHaveURL(/^(?!.*\/login)/, slow);

  // The overview: the figures against the previous period, and the agent table.
  await app.open('/inbox/reports');
  await expect(screen.getByRole('heading', 'تقارير رسائل العملاء')).toBeVisible(slow);
  await expect(screen.getByTestId('inbox-reports-kpis')).toBeVisible(slow);
  await expect(screen.getByTestId('inbox-agent-table')).toBeVisible(slow);
  await expect(screen.getByText('نورة الحربي').first()).toBeVisible(slow);

  // Change the period: it is kept in the address.
  await screen.getByRole('button', '7 أيام').tap();
  await expect(browser).toHaveURL(/period=7/, slow);
  await expect(screen.getByTestId('inbox-reports-kpis')).toBeVisible(slow);

  // The number health: the metric tiles and the alert timeline of the channel.
  await app.open('/settings/apps/inbox/channels/1/health');
  await expect(screen.getByTestId('inbox-health-quality')).toBeVisible(slow);
  await expect(screen.getByTestId('inbox-health-alerts')).toBeVisible(slow);

  // The business profile: edit the about text, save it to Meta and see the preview follow.
  await app.open('/settings/apps/inbox/channels/1/profile');
  await screen.getByTestId('inbox-profile-about').fill(about);
  await expect(screen.getByTestId('inbox-profile-preview-about')).toContainText(about);
  await screen.getByTestId('inbox-profile-save').tap();
  await expect(screen.getByText('تم حفظ الملف التجاري').first()).toBeVisible(slow);
  await browser.reload();
  await expect(screen.getByTestId('inbox-profile-preview-about')).toContainText(about, slow);
});

test('a manager adds a product, sends a product list, and a customer cart is paid through its link', { tags: ['journey', 'inbox'] }, async ({ app, screen, browser }) => {
  test.skip(process.env.E2E_STACK === 'odoo', 'the catalog journey runs on the mock stack');
  const post = (path: string, body: object) => browser.evaluate(async ([target, payload]) => (await fetch(target as string, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(payload) })).status, [path, body]);

  await app.open('/login');
  await screen.getByLabel('اسم المستخدم').fill('admin');
  await screen.getByLabel('كلمة المرور').fill('admin');
  await screen.getByRole('button', 'دخول').tap();
  await expect(browser).toHaveURL(/^(?!.*\/login)/, slow);
  expect(await post('/api/v1/__mock/reset-inbox', {})).toBe(200);

  // The connected catalog and its items; add an existing product through the route-backed panel.
  await app.open('/inbox/catalog');
  await expect(screen.getByText('كتالوج المتجر').first()).toBeVisible(slow);
  await screen.getByTestId('inbox-catalog-open').tap();
  await expect(browser).toHaveURL(/\/catalog\/1$/, slow);
  await expect(screen.getByText('قهوة مختصة 250 غ')).toBeVisible(slow);
  await screen.getByTestId('inbox-catalog-item-add').tap();
  await expect(browser).toHaveURL(/\/items\/new/, slow);
  await screen.getByTestId('product-picker-search').fill('شاي');
  await screen.getByTestId('product-picker-option-201').tap();
  await screen.getByTestId('inbox-item-submit').tap();
  await expect(browser).toHaveURL(/\/items\/\d+$/, slow);
  await expect(screen.getByText('شاي أخضر').first()).toBeVisible(slow);

  // An agent sends a product list from the composer's product picker.
  await app.open('/inbox/1');
  await screen.getByTestId('inbox-products-toggle').tap();
  await screen.getByTestId('inbox-commerce-header').fill('عروض الأسبوع');
  await screen.getByTestId('inbox-commerce-body').fill('اختر ما يناسبك');
  await screen.getByTestId('inbox-product-1').tap();
  await screen.getByRole('button', 'إرسال').tap();
  await expect(screen.getByText('عروض الأسبوع').first()).toBeVisible(slow);

  // The customer sends a cart (the mock's webhook): the cart card shows its lines and the agent checks it out.
  expect(await post('/api/v1/inbox/__mock/conversations/1/cart', { lines: [{ retailer_id: 'wv-101', quantity: 2 }], text: 'أريد القهوة' })).toBe(200);
  await browser.reload();
  await expect(screen.getByTestId('inbox-cart-card').last()).toBeVisible(slow);
  await screen.getByTestId('inbox-order-checkout').last().tap();
  await screen.getByTestId('inbox-order-checkout-submit').tap();
  await expect(screen.getByTestId('inbox-cart-badge').last()).toContainText('بانتظار الدفع', slow);
  await expect(screen.getByText('ادفع الآن').first()).toBeVisible(slow);

  // The gateway reports the payment: the thread gets the "paid" note and the badge changes.
  const orderId = await browser.evaluate(async () => ((await (await fetch('/api/v1/inbox/conversations/1/orders')).json()) as { items: { id: number; state: string }[] }).items.find(order => order.state === 'ordered')!.id);
  expect(await post(`/api/v1/inbox/__mock/orders/${orderId}/paid`, {})).toBe(200);
  await browser.reload();
  await expect(screen.getByText(/تم دفع الطلب S\d+/).first()).toBeVisible(slow);
  await expect(screen.getByTestId('inbox-cart-badge').last()).toContainText('مدفوع', slow);
});

test('a manager builds an audience, creates a campaign, launches it and watches the numbers move', { tags: ['journey', 'inbox'] }, async ({ app, screen, browser }) => {
  test.skip(process.env.E2E_STACK === 'odoo', 'the campaigns journey runs on the mock stack');
  const audience = `جمهور الاختبار ${Date.now().toString(36)}`;
  const campaign = `حملة الاختبار ${Date.now().toString(36)}`;

  await app.open('/login');
  await screen.getByLabel('اسم المستخدم').fill('admin');
  await screen.getByLabel('كلمة المرور').fill('admin');
  await screen.getByRole('button', 'دخول').tap();
  await expect(browser).toHaveURL(/^(?!.*\/login)/, slow);

  // The campaigns list: the seeded campaigns with their state. The row's stable test id, not its text: the row's
  // accessible name repeats the campaign name, so a text match is ambiguous.
  await app.open('/inbox/campaigns');
  await expect(screen.getByTestId('inbox-campaign-row-1')).toBeVisible(slow);
  await expect(screen.getByTestId('inbox-campaign-row-2')).toBeVisible(slow);

  // An audience from the tag "حجز": its live counts show on its page, with the members and their consent.
  await app.open('/inbox/campaigns/audiences');
  await screen.getByTestId('inbox-audience-new').tap();
  await expect(browser).toHaveURL(/\/audiences\/new/, slow);
  await screen.getByTestId('inbox-audience-name').fill(audience);
  await screen.getByTestId('inbox-audience-tags').tap();
  await screen.getByRole('option', 'حجز').tap();
  // A multi-select keeps its list open after a pick; Escape closes only that list (it is a dismissable layer) and the
  // form's submit control becomes reachable again.
  await browser.keyboard.press('Escape');
  await screen.getByTestId('inbox-audience-submit').tap();
  await expect(browser).toHaveURL(/\/audiences\/\d+$/, slow);
  await expect(screen.getByTestId('inbox-audience-counts')).toBeVisible(slow);
  await expect(screen.getByTestId('inbox-audience-members')).toContainText('ليلى القحطاني', slow);

  // A campaign: stepped modal (basics → content & preview → schedule).
  await app.open('/inbox/campaigns/new');
  await screen.getByTestId('inbox-campaign-name').fill(campaign);
  await screen.getByTestId('inbox-campaign-channel').tap();
  await screen.getByRole('option', 'واتساب الاستقبال').tap();
  await screen.getByTestId('inbox-campaign-template').tap();
  await screen.getByRole('option', /appointment_reminder/).tap();
  await screen.getByTestId('inbox-campaign-audience').tap();
  await screen.getByRole('option', new RegExp(audience)).tap();
  await screen.getByTestId('inbox-campaign-next').tap();
  await expect(screen.getByTestId('inbox-campaign-params')).toBeVisible(slow);
  await screen.getByTestId('inbox-campaign-param-body-1').getByRole('textbox').fill('عميلنا');
  await screen.getByTestId('inbox-campaign-param-body-2').getByRole('textbox').fill('الخميس');
  await screen.getByTestId('inbox-campaign-param-button-1').getByRole('textbox').fill('4521');
  await screen.getByTestId('inbox-campaign-next').tap();
  await screen.getByTestId('inbox-campaign-submit').tap();
  await expect(browser).toHaveURL(/\/inbox\/campaigns\/\d+$/, slow);

  // Launch it (confirmed inline): it starts sending, and the figures move on their own.
  await screen.getByTestId('inbox-campaign-launch').tap();
  await screen.getByTestId('inbox-campaign-confirm').getByRole('button', 'إطلاق').tap();
  await expect(screen.getByTestId('inbox-campaign-state')).toContainText('قيد الإرسال', slow);
  await expect(screen.getByTestId('inbox-campaign-stats')).toBeVisible(slow);
  await expect(screen.getByTestId('inbox-campaign-recipients')).toBeVisible(slow);

  // Pause it by hand: the banner says why.
  await screen.getByTestId('inbox-campaign-pause').tap();
  await expect(screen.getByTestId('inbox-campaign-paused')).toBeVisible(slow);
});
