# Part of Odoo. See LICENSE file for full copyright and licensing details.
from . import (
    access_service,
    auth_passkey_key,
    base,
    entitlement_service,
    entitlement_service_seats,
    entitlement_service_storage,
    feature_registry,
    first_administrator,
    ir_attachment,
    ir_binary,
    ir_http,
    ir_websocket,
    maintenance,
    maintenance_access,
    maintenance_authority,
    maintenance_event,
    module_load_guard,
    outbound_mail,
    read_only_guard,
    res_company,
    res_users,
    sms_gateway,
    storage_ledger,
    storage_orphan_check,
    tenant_branch,
    tenant_profile,
)

# support_account extends the tenant profile that tenant_profile defines, so it loads after it.
# isort: split
from . import restore_handover, support_account, support_visit, support_visit_audit
