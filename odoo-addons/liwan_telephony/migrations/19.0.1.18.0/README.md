The three new settings columns are filled with their declared defaults by Odoo's column initialisation and the three new tables start empty, so no stored record is converted.

Access does change: the upgrade runs `_liwan_repair_builtin_role_grants`, which adds `telephony.calls.monitor` to the existing telephony manager role. Everyone who holds that role gains the capability to listen to live queue calls. Live calls open to them only where the `telephony.monitoring` feature is enabled.
