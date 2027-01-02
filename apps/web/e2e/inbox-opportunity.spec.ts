import { expect, test, type Page } from '@playwright/test'
import { ACCEPTANCE_ORIGIN, openShell, signIn } from './support/realOdooSession'

// Customer message to opportunity and back (register rows CRM-140 and CRM-141) in the browser against scratch Odoo.
// The WhatsApp channel, its two conversations and the opportunity holding the second contact's phone come from
// tools/e2e_seed.py. Nothing here reaches Meta or a model.
test.skip(process.env.E2E_REAL_ODOO !== '1', 'needs the scratch Odoo stack (deploy/ci/e2e-odoo.sh)')

test.beforeEach(async ({ page }, info) => {
  expect(new URL(String(info.project.use.baseURL)).origin).toBe(ACCEPTANCE_ORIGIN)
  await signIn(page, 'inbox_crm_agent')
})

const linkedCard = (page: Page) => page.getByTestId('inbox-opportunity-linked')

/** Opens the contact's conversation from the inbox list, then its details panel; returns the conversation id. */
async function openConversationDetails(page: Page, contact: string): Promise<number> {
  await openShell(page, '/inbox')
  await page.getByTestId('inbox-list').getByRole('link', { name: new RegExp(contact) }).click()
  await page.waitForURL(/\/inbox\/\d+/)
  const id = Number(new URL(page.url()).pathname.split('/')[2])
  await page.getByTestId('inbox-info-toggle').click()
  await page.waitForURL(/\/inbox\/\d+\/info/)
  return id
}

async function linkedOpportunity(page: Page, conversation: number): Promise<number | null> {
  const response = await page.request.get(`/api/v1/inbox/conversations/${conversation}/opportunity`)
  expect(response.status()).toBe(200)
  return (await response.json()).opportunity?.id ?? null
}

async function opportunityTotal(page: Page): Promise<number> {
  const response = await page.request.get('/api/v1/crm/opportunities?limit=1')
  expect(response.status()).toBe(200)
  return (await response.json()).total
}

test('[CRM-140] a conversation becomes an opportunity and both sides still link to each other after a reload', async ({ page }) => {
  const contact = 'سارة الحربي'
  const conversation = await openConversationDetails(page, contact)

  // A retry of this test finds the link its first attempt made; the scratch database itself starts without one.
  if (!await linkedOpportunity(page, conversation)) {
    const before = await opportunityTotal(page)
    await expect(page.getByTestId('inbox-opportunity-none')).toBeVisible()
    await page.getByTestId('inbox-opportunity-create').click()
    await expect(linkedCard(page)).toContainText(contact)
    expect(await opportunityTotal(page)).toBe(before + 1)
  }
  await page.reload()
  await expect(linkedCard(page)).toContainText(contact)
  const opportunity = await linkedOpportunity(page, conversation)
  expect(opportunity).not.toBeNull()

  // Conversation to opportunity: the page carries the channel source and lists the thread it came from.
  await page.getByTestId('inbox-opportunity-open').click()
  await page.waitForURL(url => url.pathname === `/crm/opportunities/${opportunity}`)
  const record = await (await page.request.get(`/api/v1/crm/opportunities/${opportunity}`)).json()
  expect(record.source?.name).toContain('واتساب')
  await page.reload()
  const threads = page.getByTestId('crm-conversation-list')
  await expect(threads).toContainText(contact)

  // Opportunity back to the same conversation.
  await threads.getByRole('link', { name: contact }).click()
  await page.waitForURL(url => url.pathname === `/inbox/${conversation}`)
  await page.getByTestId('inbox-info-toggle').click()
  await expect(linkedCard(page)).toContainText(contact)
})

test('[CRM-141] a phone already on an open opportunity links it and creates no second one', async ({ page }) => {
  const contact = 'ماجد الفهد'
  const conversation = await openConversationDetails(page, contact)
  const before = await opportunityTotal(page)

  // A retry finds the link its first attempt made; unlinking answers 204 either way.
  expect((await page.request.delete(`/api/v1/inbox/conversations/${conversation}/opportunity`)).status()).toBe(204)
  await page.reload()
  await page.getByTestId('inbox-opportunity-create').click()
  const picker = page.getByTestId('inbox-opportunity-picker')
  await expect(picker).toContainText(contact)
  expect(await opportunityTotal(page)).toBe(before)

  await picker.locator('[data-testid^="inbox-opportunity-pick-option-"]').first().click()
  await page.getByTestId('inbox-opportunity-confirm').click()
  await expect(linkedCard(page)).toContainText(contact)
  await page.reload()
  await expect(linkedCard(page)).toContainText(contact)
  expect(await opportunityTotal(page)).toBe(before)
})
