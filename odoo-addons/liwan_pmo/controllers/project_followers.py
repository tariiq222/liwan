# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from .records import get_visible_record
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    declare_read_capability_scope,
    requires_feature,
)
from odoo.addons.liwan_pmo.models.project_project import LiwanCharterState


def _dump_followers(project):
    return [{'id': u.id, 'name': u.name} for u in project._liwan_shown_followers().sorted('name')]


def _user(value, adding=False):
    """The person VALUE names. Vendor support is never added; a row it already has can still be removed."""
    is_int = isinstance(value, int) and not isinstance(value, bool)
    user = request.env['res.users'].browse(int(value)).exists() if is_int else None
    refused = adding and user and request.env['liwan.access.service']._liwan_is_vendor_support(user)
    if not user or refused or user.share or not user.active:
        raise ApiError(422, 'invalid', "user_id must be an active internal user", field='user_id')
    return user


class ProjectFollowerController(http.Controller):

    @http.route('/api/v1/projects/<int:project_id>/followers', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('pmo.enabled', operation='read')
    def list_followers(self, project_id):
        declare_read_capability_scope('pmo.projects.read')
        return _dump_followers(get_visible_record('project.project', project_id))

    @http.route('/api/v1/projects/<int:project_id>/followers', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('pmo.enabled', operation='write')
    def add_follower(self, project_id, user_id=None, **_):
        project = get_visible_record('project.project', project_id)
        project._liwan_add_follower(_user(user_id, adding=True))
        return _dump_followers(project)

    @http.route('/api/v1/projects/<int:project_id>/followers/<int:user_id>', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature('pmo.enabled', operation='write')
    def remove_follower(self, project_id, user_id, **_):
        project = get_visible_record('project.project', project_id)
        try:
            project._liwan_remove_follower(_user(user_id))
        except LiwanCharterState as e:
            raise ApiError(409, 'charter_state', str(e)) from e
        return _dump_followers(project)
