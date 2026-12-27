# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Hooks that link meetings to the records of other applications.

The meetings application knows no other application. A bridge addon (for
projects and tasks: liwan_meetings_pmo) inherits this model and fills the
hooks; without one every meeting has no project and no linked task, and
the API keeps its payload shape with null values (ruling H.1). Every hook
runs in the caller's environment.
"""
from odoo import api, models
from odoo.exceptions import ValidationError

from odoo.addons.liwan_api.controllers.common import ApiError

UNSUPPORTED_PROJECT = 'project_id is not supported: the projects application is not installed'


class LiwanMeetingLinks(models.AbstractModel):
    _name = 'liwan.meeting.links'
    _description = 'Meeting links to other applications'
    _liwan_scope = 'global'

    @api.model
    def _liwan_link_fields(self):
        """Fields the bridges add to meetings; they follow the content edits of a scope."""
        return frozenset()

    @api.model
    def _liwan_project_id(self, record):
        """The id of the project linked to a meeting, series or recommendation, or None."""
        return

    @api.model
    def _liwan_project_ref(self, record):
        """``{'id', 'name'}`` of the linked project when the caller may read it, else None."""
        return

    @api.model
    def _liwan_project_ref_by_id(self, record, project_id):
        """Like ``_liwan_project_ref`` for a stored project id (minutes topics, snapshots)."""
        return

    @api.model
    def _liwan_project_domain(self, project_id):
        """Domain of a list's ``?project_id=`` filter; without projects the filter is ignored."""
        return []

    @api.model
    def _liwan_check_project(self, project_id):
        """Validate the project a meeting, a series or a recommendation links to and return its id.

        Without a bridge every project id is refused, so linking fails before an unknown
        ``project_id`` reaches the ORM; clearing the link stays open (``_liwan_project_vals``).
        """
        raise ApiError(422, 'invalid', UNSUPPORTED_PROJECT, field='project_id')

    @api.model
    def _liwan_project_vals(self, project_id):
        """Values that link a record to ``project_id`` (an id) or clear the link (False)."""
        if not project_id:
            return {}
        raise ApiError(422, 'invalid', UNSUPPORTED_PROJECT, field='project_id')

    @api.model
    def _liwan_check_topic_project(self, project_id, stored_project_id=None):
        """Validate the project of a minutes topic; raise ValidationError when it is not usable.

        ``stored_project_id`` is the project the topic holds now: sending it back is no new link.
        """
        raise ValidationError(self.env._('Minutes topic projects need the projects application.'))

    @api.model
    def _liwan_linked_resolution_ids(self, resolutions):
        """Ids of ``resolutions`` followed on a linked record of another application, archived links included."""
        return set()

    @api.model
    def _liwan_readable_links(self, resolutions):
        """``{resolution_id: {'task_id', 'state', 'company_id', 'project_id'}}`` of links the caller can read now."""
        return {}

    @api.model
    def _liwan_snapshot_project_id(self, record):
        """Like ``_liwan_project_id`` for the frozen minutes, for the reason of ``_liwan_snapshot_links``."""
        return

    @api.model
    def _liwan_snapshot_links(self, resolutions):
        """Like ``_liwan_readable_links`` for the frozen minutes, whatever the other application's feature is now.

        A snapshot is written once, so a link left out of it is lost; the serializers apply the feature on read.
        """
        return {}

    @api.model
    def _liwan_resolution_execution_domain(self, states):
        """Resolution domain matching the serializer's execution projection."""
        return [('state', 'in', states)]
