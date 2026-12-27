# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Project and task links of meetings: the hooks of liwan.meeting.links, filled by the bridge.

Documented elevated read: ``_liwan_linked_resolution_ids`` searches converted
tasks, archived ones included, with an elevated search restricted to the
given recommendation ids, because a converted recommendation stays frozen
even when the caller cannot read its task. It returns ids only. Every other
hook reads projects and tasks in the caller's environment.
"""
from odoo import api, models
from odoo.exceptions import AccessError, MissingError, ValidationError
from odoo.fields import Domain

from odoo.addons.liwan_api.controllers.common import ApiError, get_record

PMO_FEATURE = 'pmo.enabled'
TASK_EXECUTION_STATES = {
    '1_done': 'done',
    '1_canceled': 'cancelled',
}


class LiwanMeetingProjectLinks(models.AbstractModel):
    _inherit = 'liwan.meeting.links'

    @api.model
    def _liwan_link_fields(self):
        return super()._liwan_link_fields() | {'project_id'}

    @api.model
    def _liwan_project_id(self, record):
        return (record.project_id.id or None) if self.env['liwan.entitlement.service']._liwan_feature_read(PMO_FEATURE) else None

    @api.model
    def _liwan_project_ref(self, record):
        return self._liwan_visible_project_ref(record.project_id)

    @api.model
    def _liwan_project_ref_by_id(self, record, project_id):
        if not project_id:
            return None
        return self._liwan_visible_project_ref(self.env['project.project'].browse(project_id))

    @api.model
    def _liwan_visible_project_ref(self, project):
        if not project or not self.env['liwan.entitlement.service']._liwan_feature_read(PMO_FEATURE):
            return None
        if not self.env['liwan.access.service']._liwan_has_capability(self.env.user, 'pmo.projects.read'):
            return None
        try:
            if not project.exists():
                return None
            project.check_access('read')
        except AccessError:
            return None
        if project.company_id != self.env.company:
            return None
        return {'id': project.id, 'name': project.name}

    @api.model
    def _liwan_project_domain(self, project_id):
        return [('project_id', '=', project_id)]

    @api.model
    def _liwan_check_project(self, project_id):
        self.env['liwan.entitlement.service'].require(PMO_FEATURE)
        try:
            project = get_record('project.project', project_id)
        except MissingError:
            # The fixed wording every missing record gets, so an unknown project leaks nothing; a project
            # the caller cannot see gets that 404 only when the caller may open projects at all.
            self._liwan_require_projects_read()
            raise ApiError(404, 'not_found', self.env._('Record does not exist'), field='project_id') from None
        if project.company_id != self.env.company:
            raise ApiError(422, 'invalid', 'project_id must belong to the current company', field='project_id')
        project.check_access('read')
        return project.id

    @api.model
    def _liwan_require_projects_read(self):
        """A genuine 422 for a caller who cannot read projects at all; a reader's hidden project is not-found."""
        if not self.env['liwan.access.service']._liwan_has_capability(self.env.user, 'pmo.projects.read'):
            raise ApiError(422, 'invalid', 'project_id must be a project you can read', field='project_id')

    @api.model
    def _liwan_project_vals(self, project_id):
        if project_id:
            # Linking is a write owned by the projects application (R10); clearing the link stays open.
            self.env['liwan.entitlement.service'].require(PMO_FEATURE)
        return {'project_id': project_id or False}

    @api.model
    def _liwan_check_topic_project(self, project_id, stored_project_id=None):
        if project_id != stored_project_id:
            # The editor sends the whole form back, so only a new link is a write of the projects application.
            self.env['liwan.entitlement.service'].require(PMO_FEATURE)
        project = self.env['project.project'].browse(project_id).exists()
        if not project or project.company_id != self.env.company:
            raise ValidationError(self.env._('Minutes topic project is not available in the current company.'))
        project.check_access('read')

    @api.model
    def _liwan_linked_resolution_ids(self, resolutions):
        linked = super()._liwan_linked_resolution_ids(resolutions)
        if not resolutions:
            return linked
        tasks = self.env['project.task'].with_context(active_test=False).sudo().search_fetch(
            [('resolution_id', 'in', resolutions.ids)], ['resolution_id'],
        )
        return linked | {task.resolution_id for task in tasks}

    @api.model
    def _liwan_readable_links(self, resolutions):
        return super()._liwan_readable_links(resolutions) | self._liwan_task_links(resolutions, self._liwan_readable_task_domain())

    @api.model
    def _liwan_snapshot_project_id(self, record):
        return record.project_id.id or None

    @api.model
    def _liwan_snapshot_links(self, resolutions):
        return super()._liwan_snapshot_links(resolutions) | self._liwan_task_links(resolutions, self._liwan_task_domain())

    @api.model
    def _liwan_task_links(self, resolutions, domain):
        """The link entries of ``resolutions`` whose task matches ``domain``; none when the caller has no task domain."""
        if domain is None or not resolutions:
            return {}
        links = {}
        tasks = self.env['project.task'].search(domain + [('resolution_id', 'in', resolutions.ids)])
        for task in tasks:
            if task.resolution_id:
                links[task.resolution_id] = {
                    'task_id': task.id,
                    'state': TASK_EXECUTION_STATES.get(task.state, 'in_progress'),
                    'company_id': task.company_id.id,
                    'project_id': task.project_id.id,
                }
        return links

    @api.model
    def _liwan_readable_task_domain(self):
        if not self.env['liwan.entitlement.service']._liwan_feature_read(PMO_FEATURE):
            return None
        return self._liwan_task_domain()

    @api.model
    def _liwan_task_domain(self):
        """The linked tasks the caller's own rights reach, or None; the feature is left to the caller."""
        Task = self.env['project.task']
        if not self.env['liwan.access.service']._liwan_has_capability(self.env.user, 'pmo.tasks.read') or not Task.has_access('read'):
            return None
        return [
            ('resolution_id', '>', 0),
            ('company_id', '=', self.env.company.id),
            ('project_id.company_id', '=', self.env.company.id),
            ('project_id.active', '=', True),
            ('active', '=', True),
        ]

    @api.model
    def _liwan_resolution_execution_domain(self, states):
        base = Domain(super()._liwan_resolution_execution_domain(states))
        domain = self._liwan_readable_task_domain()
        if domain is None:
            return list(base)
        # Fetch only the two projection fields, in ordinary ACL/rule scope. Never
        # interpret hidden or archived tasks, and never fetch recommendation content.
        tasks = self.env['project.task'].search_fetch(domain, ['resolution_id', 'state'])
        linked_ids = [task.resolution_id for task in tasks]
        matching_ids = [task.resolution_id for task in tasks if TASK_EXECUTION_STATES.get(task.state, 'in_progress') in states]
        return list(Domain.OR([
            Domain('id', 'in', matching_ids),
            base & Domain('id', 'not in', linked_ids),
        ]))
