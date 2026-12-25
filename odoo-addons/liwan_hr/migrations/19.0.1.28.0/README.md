Adds the required `approval_mode` column to the company leave settings. Odoo fills existing rows with the field default (`manager_then_hr`) when it creates the column, so no data is moved.
Also adds the nullable column `hr_leave.liwan_manager_decider_id`; existing rows stay empty and no data is moved.
