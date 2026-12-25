# Tenant data export: operator note

The export is built by the Odoo cron `Build the tenant data export` (every 2 minutes) and cleaned by the cron
`Expire tenant data exports` (hourly). Nothing here needs the control plane.

- **Where it writes:** `<filestore>/tenant_exports/<job id>-<random>/`, never an attachment, so it does not count against the
  tenant's storage quota. The build writes the workbooks and the copied files under `work/tree/`, then packs them into
  `export.zip` in the same directory. `work/` is deleted when the export is published; `export.zip` is what is downloaded.
- **Packing:** the last part of the build counts the files, 100,000 in a step, and then appends the tree to the zip in steps
  of at most 256 MiB of source or 20,000 files. A single file is never split, so one larger than 256 MiB is a step of its
  own. The directory of the zip is collected in `work/directory` and copied behind the entries by the last step, so the memory
  of a step does not grow with what is already packed. A step that is killed is cut back to the last committed part and
  repeated. The file is a valid zip only once the export is `done`.
- **Disk:** sources and zip exist together while packing, but the packed sources are deleted at the start of the step after
  their commit, so at most one part exists twice. Before a build starts it needs free space for every stored file of the
  tenant, plus half the database size, plus 256 MiB for that part, plus 1 GiB of margin (which also holds the directory of the
  zip and its copy in `work/`, about 0.5 KB per file). Each packing step needs free space for its own part, at most 256 MiB.
  Below either the job fails with `insufficient_disk` and the requester gets a bell notice. Size the filestore volume for one
  finished export plus one running build. Only the latest finished export is kept; it is deleted 7 days after it finished. A
  new export deletes the previous archive only after its own result is committed, so a build that fails to finish leaves the
  previous archive downloadable.
- **Download:** `GET` and `HEAD` of `/api/v1/admin/tenant-export/<id>/download` serve the zip with its length, an ETag and
  byte ranges, so a cut download resumes. The file is read in small blocks and never held in memory, and the download pauses
  for a millisecond after every MiB so that it never holds up the live updates of the evented worker. Odoo's `x_sendfile`
  option must stay off (its default): with it Odoo sends no body and expects a web server that reads the filestore.
- **Through the guards:** both send exactly this download to Odoo's evented port (8072), not through the web server or an HTTP
  worker. 2 run at once per tenant and 4 per guard process; one more gets 429 and may retry after 60 seconds. There is no total
  time limit: a download is cut after 5 to 10 minutes without progress, and within 30 seconds of the tenant being disabled or
  put in maintenance. A cut download can be resumed. A replaced or expired export answers 404: download the new one. A resume
  whose `If-Match` or `If-Unmodified-Since` does not fit the file published under that id answers 412: start again. The rest is
  in [Export download](../../deploy/shared/README.md#export-download).
- **Download log:** a row in `liwan.tenant.export.log` means the download was granted, not that it arrived. A `GET` from the
  first byte always writes one. A `GET` of a later range writes one too, unless that account has a row for that export from
  the last hour: then it continues that download. A long download that resumes later than that writes one more row. `HEAD`, a
  refusal and an answer without the file (304, 412, 416) write none.
- **Time limits:** each cron run does steps of at most 20,000 rows, 100 records' files or one part of the zip and commits after
  every step. It starts no further step after 20 seconds and then triggers the next run at once, which continues from the
  committed progress. The longest step is one part of the zip (about 13 seconds of compression), so a run stays inside Odoo's
  default limits for a cron worker, 60 seconds of processor time (`limit_time_cpu`) and 120 seconds of real time
  (`limit_time_real_cron`), and no limit has to be raised. Other due jobs of the tenant and other tenants run in between. A
  step that raises is retried first thing in the next run, at the usual 2-minute interval, three times, then the job fails
  with `build_failed` (the cron itself does not fail, so Odoo never deactivates it).
- **Rate limit:** one request per tenant per 24 hours; a failed build does not use the allowance.
- **Support:** a stuck job shows `steps_done` / `steps_total` in `GET /api/v1/admin/tenant-export`. The total grows once,
  when the number of parts of the zip becomes known. A job older than 3 days fails with `timeout`. Leftover directories that
  no job refers to, and a `work/` left beside a published zip, are removed by the expiry cron.
- **Upgrade to `liwan_api` 19.0.1.11.1:** a finished export of an earlier version has no zip file, so it expires with the
  upgrade and the administrator can request a new one at once. A running one starts again.
