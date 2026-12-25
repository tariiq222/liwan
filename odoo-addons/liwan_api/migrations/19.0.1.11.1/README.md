# Tenant export: one zip file on the disk

Version 19.0.1.11.1 packs an export into one real zip file at build time and serves that file. There is no schema change;
only existing exports are touched, by `post-expire_tree_exports.py`:

- A finished export of an earlier version exists only as a directory tree, which can no longer be downloaded. It becomes
  `expired` and loses its `archive_name`, so the expiry cron (hourly) deletes the directory. It expired before its
  `expires_at`, so it does not hold back the next request: the page offers a new one at once.
- A running export goes back to `requested`, as in 19.0.1.11.0, and its build starts again in a new directory. The request
  date is unchanged, so the 3-day limit still counts from the request.

A finished export whose zip file exists is kept, so running the script again changes nothing.
