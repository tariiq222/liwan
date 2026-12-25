# Tenant export size as int8

Version 19.0.1.11.0 stores `size_bytes` of `liwan.tenant.export` as an `int8` (`BigInteger`): an archive above 2^31 - 1
bytes did not fit the `int4` column, so its export could never finish. Odoo converts the existing column to the new type
during the ordinary `-u` load and every stored value stays the same, so no data migration is needed.
