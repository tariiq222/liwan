`res.company.liwan_establishment_name` is a new stored computed field: the name of the root company on every company of the establishment. No script: the ORM computes a new stored field for every existing company, archived ones included, while it adds the column.

Before the upgrade, clear every document that waits for an answer from ZATCA (posted, not accepted, with a chain index): send it again until ZATCA answers. Its signature covers the XML built by the old version, and this version names a branch and its commercial registration differently, so the XML built after the upgrade no longer matches that signature.

Documents ZATCA accepted keep their XML and QR code; a reprint of an older invoice of a branch shows the head office name in the letterhead.
