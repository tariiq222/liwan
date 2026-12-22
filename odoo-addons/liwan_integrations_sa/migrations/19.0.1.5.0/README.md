# 19.0.1.5.0

No data migration. This version adds signed outbound events: five new tables (`liwan.integration.endpoint`,
`liwan.integration.event`, `liwan.integration.event.counter`, `liwan.integration.dispatch`,
`liwan.integration.delivery`), their ACL rows and company rules, and three crons (send due events every minute,
settle attempts that recorded no result every five minutes, purge events older than 30 days daily). No existing
column, row or secret changes shape, so the module upgrade creates everything from the model and data files.
