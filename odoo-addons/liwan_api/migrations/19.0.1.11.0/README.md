# Tenant export: size as int8, running exports restarted

Version 19.0.1.11.0 stores `size_bytes` of `liwan.tenant.export` as an `int8` (`BigInteger`): an archive above 2^31 - 1
bytes did not fit the `int4` column, so its export could never finish. Odoo converts the existing column to the new type
during the ordinary `-u` load and every stored value stays the same.

The temporaries of a build are now named `.part~` instead of `.part`. A directory the previous version was building can hold
old `.part` leftovers, which the new code would take for exported files, so `post-restart_running_exports.py` puts a running
export back to `requested` and its build starts again in a new directory. The expiry cron deletes the old one. The request
date is unchanged, so the 3-day limit still counts from the request. Finished exports are not touched.
