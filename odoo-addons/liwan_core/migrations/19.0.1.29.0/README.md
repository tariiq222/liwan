New capability `settings.subscription.manage` (and its group), the only right to act on the workspace subscription.
`settings.branding.manage` now covers the company colours only. The built-in `system_admin` and `vendor_support`
roles get the new key from the data file and the built-in role repair on upgrade (vendor support only reads with it).
No custom role is changed, so nothing to migrate: a custom role that holds branding keeps branding only, and a system
administrator grants it the new capability if it should manage the subscription.

Before the release, run this read query on each workspace and tell the customer about every row:

```sql
SELECT r.id, r.name_ar, r.name_en, r.active,
       COUNT(DISTINCT a.user_id) FILTER (WHERE u.active) AS users
  FROM liwan_access_role r
  JOIN liwan_access_role_permission_rel rel ON rel.role_id = r.id
  JOIN liwan_access_permission p ON p.id = rel.permission_id
  LEFT JOIN liwan_access_assignment a ON a.role_id = r.id
  LEFT JOIN res_users u ON u.id = a.user_id
 WHERE r.type = 'custom' AND p.key = 'settings.branding.manage'
 GROUP BY r.id;
```
