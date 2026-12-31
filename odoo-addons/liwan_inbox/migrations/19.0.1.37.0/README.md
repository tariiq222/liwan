# 19.0.1.37.0

The inbox department is now a team (`liwan.inbox.team`); "department" is left to HR. `pre-rename-department-to-team.py` renames
in place, before the models load: the table `liwan_inbox_department` and its sequence, the relation
`liwan_inbox_department_user_rel`, the `department_id` column of that relation and of the seven linked tables, and every index
and constraint named after them. It carries `visibility_policy` from `department` to `team`. Rows keep their ids. A database
that has both `liwan_inbox_department` and `liwan_inbox_team` stops the upgrade: the operator keeps one of them.

A tenant export that is mid-build during the upgrade still names the `inbox_departments` dataset in its stored plan, ends as `build_failed`, and can simply be requested again.

- The script writes no Odoo metadata. The update creates the new model, field, access and rule records, and the cleanup at its
  end removes the old ones. That cleanup drops no renamed table or column: the old model is not in the registry
  (`odoo/addons/base/models/ir_model.py:333-353`) and the old columns no longer exist (`:864-879`).
- The constraints and indexes are renamed too, so the update finds the objects it expects instead of adding a second set beside
  them, and the cleanup has nothing to drop under an old name (`IrModelConstraint.unlink`, `ir_model.py:1881-1931`). A renamed
  foreign key is accepted as it is (`odoo/orm/registry.py:934-970`), so `ir_model_constraint` keeps the seven
  `..._department_id_fkey` rows Odoo wrote for the old names; nothing reads them before an uninstall, which drops the tables.
- Odoo runs every `pre` script of an upgrade before any `post` script (`odoo/modules/migration.py:149`), so on a database older
  than 19.0.1.35.0 `19.0.1.35.0/post-grant-channel-and-team-modules.py` reads the renamed table.
