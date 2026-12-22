# 19.0.1.0.0

First version of the bridge. It defines no model and no data: it registers one notification kind
(`integrations.endpoint_disabled`) and implements the `_liwan_notify_endpoint_disabled` hook of
`liwan.integration.endpoint`. No existing data changes.
