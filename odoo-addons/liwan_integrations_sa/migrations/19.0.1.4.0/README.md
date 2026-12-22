# 19.0.1.4.0

No data migration. This version adds integration keys: four new tables (`liwan.integration.key`,
`liwan.integration.key.usage`, `liwan.integration.key.bucket`, `liwan.integration.key.audit`), their ACL rows and
company rules, the machine identity of the `integration_key` auth method (`user_integration_key` and its group
`group_integration_key`) and the hourly cron that deletes rate buckets older than 24 hours. No existing column, row or
secret changes shape, so the module upgrade creates everything from the model and data files; the data file makes the
machine identity a member of every existing company on each upgrade.
