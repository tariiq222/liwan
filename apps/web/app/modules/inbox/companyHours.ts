/** The company's working hours are base data: they stay open while any module that reads them is on. */
export const INBOX_COMPANY_HOURS_FEATURES = ['inbox.automation', 'inbox.campaigns', 'inbox.team'] as const
/** The company hours step of the auto-reply board, where every entry about the hours leads. */
export const INBOX_HOURS_STEP = '/inbox/rules?node=hours'
