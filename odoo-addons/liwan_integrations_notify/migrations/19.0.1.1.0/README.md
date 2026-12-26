# 19.0.1.1.0

Adds the read-only ACL row granting `liwan_integrations_sa.group_integration_key` read access to
`liwan.message.template`, and overrides `liwan.message.template.registry._liwan_send_test_sms` to
delegate SMS test sends to `liwan.integration.messaging._liwan_send`. No schema or existing rows change.
