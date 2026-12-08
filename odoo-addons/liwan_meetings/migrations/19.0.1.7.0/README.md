# 19.0.1.7.0

New table `liwan_meeting_organizer_guard`: one row per organizer, written by the organizer overlap check so that concurrent schedules serialize. Rows are created on first use, so Odoo creates the empty table and its ACL rows on upgrade and no migration code is needed.
