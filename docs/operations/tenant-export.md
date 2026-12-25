# Tenant data export: operator note

The export is built by the Odoo cron `Build the tenant data export` (every 2 minutes) and cleaned by the cron
`Expire tenant data exports` (hourly). Nothing here needs the control plane.

- **Where it writes:** `<filestore>/tenant_exports/<job id>-<random>/`, never an attachment, so it does not count against the
  tenant's storage quota. The build writes the workbooks and the copied files under `work/tree/`, then packs them into
  `export.zip` in the same directory. `work/` is deleted when the export is published; `export.zip` is what is downloaded.
- **Packing:** the last part of the build appends the tree to the zip in steps of at most 512 MiB of source or 20,000 files. A
  single file is never split, so one larger than 512 MiB is a step of its own. The end of the zip is saved after each step, so
  a step that is killed is cut back to the last committed part and repeated. The file is a valid zip only once the export is
  `done`.
- **Disk:** sources and zip exist together while packing, but the packed sources are deleted at the start of the step after
  their commit, so at most one part exists twice. Before a build starts it needs free space for every stored file of the
  tenant, plus half the database size, plus 512 MiB for that part, plus 1 GiB of margin (which also holds the directory of the
  zip, about 0.5 KB per file). Each packing step needs 512 MiB free. Below either the job fails with `insufficient_disk` and
  the requester gets a bell notice. Size the filestore volume for one finished export plus one running build. Only the latest
  finished export is kept; it is deleted 7 days after it finished. A new export deletes the previous archive only after its
  own result is committed, so a build that fails to finish leaves the previous archive downloadable.
- **Download:** `GET` and `HEAD` of `/api/v1/admin/tenant-export/<id>/download` serve the zip with its length, an ETag and
  byte ranges, so a cut download resumes. The file is read in small blocks and never held in memory. Odoo's `x_sendfile`
  option must stay off (its default): with it Odoo sends no body and expects a web server that reads the filestore.
- **Download log:** a row in `liwan.tenant.export.log` means the download was granted, not that it arrived. A `GET` from the
  first byte always writes one. A `GET` of a later range continues a download, so it writes one only when that account has none
  for that export yet. `HEAD`, a refusal and an answer without a body (304, 412, 416) write none.
- **Time limits:** each cron run does steps of at most 20,000 rows, 100 records' files or one part of the zip, commits after
  every step and stops about 60 seconds in (or when `ir.cron` reports under 25 seconds left). The next run continues from the
  committed progress, so the default `limit_time_real_cron` is enough and no limit has to be raised. A step that raises is
  retried on the next run, three times, then the job fails with `build_failed` (the cron itself does not fail, so Odoo never
  deactivates it).
- **Rate limit:** one request per tenant per 24 hours; a failed build does not use the allowance.
- **Support:** a stuck job shows `steps_done` / `steps_total` in `GET /api/v1/admin/tenant-export`. The total grows once,
  when the number of parts of the zip becomes known. A job older than 3 days fails with `timeout`. Leftover directories that
  no job refers to, and a `work/` left beside a published zip, are removed by the expiry cron.
- **Upgrade to `liwan_api` 19.0.1.11.1:** a finished export of an earlier version has no zip file, so it expires with the
  upgrade and the administrator can request a new one at once. A running one starts again.
