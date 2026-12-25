# Part of Odoo. See LICENSE file for full copyright and licensing details.
import datetime
import time

from werkzeug.exceptions import RequestedRangeNotSatisfiable
from werkzeug.http import parse_content_range_header
from werkzeug.wsgi import ClosingIterator

from odoo import http
from odoo.http import request

from .common import api_handler, error_response, requires_capability
from odoo.addons.liwan_api.models.tenant_export import refuse
from odoo.addons.liwan_api.models.tenant_export_access import TENANT_EXPORT
from odoo.addons.liwan_api.serializers.tenant_export import (
    dump_export,
    dump_export_list,
)

MODEL = 'liwan.tenant.export'
ZIP_TYPE = 'application/zip'
# The evented worker serves every open page of the server from one thread, and a client faster than the disk never makes it
# wait: after this many blocks (8 KiB each) the download pauses, so the others get their turn at least once per MiB.
BLOCKS_PER_PAUSE = 128
PAUSE = 0.001


def paced(body):
    """The blocks of ``body`` with a pause after each MiB; under gevent ``time.sleep`` runs the event loop."""
    for count, block in enumerate(body, 1):
        yield block
        if count % BLOCKS_PER_PAUSE == 0:
            time.sleep(PAUSE)


def precondition_failed(export):
    """Whether ``If-Match``, or without it ``If-Unmodified-Since``, asks for another file than the one of ``export``."""
    if tags := request.httprequest.if_match:
        return not tags.contains(export.archive_name)
    unmodified_since = request.httprequest.if_unmodified_since
    return bool(unmodified_since) and export.finished_at.replace(tzinfo=datetime.UTC) > unmodified_since


def first_byte(response):
    """Where the body of an answered GET starts, or ``None`` when the answer sends nothing (304)."""
    if response.status_code == 206:
        return parse_content_range_header(response.headers['Content-Range']).start
    return 0 if response.status_code == 200 else None


class TenantExportController(http.Controller):
    """A complete copy of the tenant's data, taken by the system administrator of the root company.

    Reading and exporting stay open while the tenant is read-only (unpaid or expired); a tenant suspended by the vendor is
    locked out before any of these routes runs. The archive is built by a cron, never inside a request.
    """

    @http.route('/api/v1/admin/tenant-export', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_capability(TENANT_EXPORT)
    def list_exports(self):
        return dump_export_list(*request.env[MODEL]._liwan_listing())

    @http.route('/api/v1/admin/tenant-export', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_capability(TENANT_EXPORT)
    def request_export(self, **payload):
        if payload:
            refuse('invalid', 'the request takes no fields', 422)
        return dump_export(request.env[MODEL]._liwan_request())

    @http.route('/api/v1/admin/tenant-export/<int:export_id>/download', type='json2', auth='user', methods=['GET', 'HEAD'], readonly=False)
    @api_handler
    @requires_capability(TENANT_EXPORT)
    def download_export(self, export_id):
        """The zip, whole or a range of it. HEAD answers the same headers, sends nothing and is not logged."""
        export = request.env[MODEL]._liwan_download(export_id)
        if precondition_failed(export):
            return error_response(412, 'precondition_failed', 'the file is not the one the request names')
        # Answered above: Werkzeug would answer a failed If-Match with status 412 and still send the file.
        environ = {name: value for name, value in request.httprequest.environ.items() if name != 'HTTP_IF_MATCH'}
        # The name of an archive is random and used for one build only, so it identifies the exact bytes.
        stream = http.Stream(
            type='path', path=str(export._liwan_zip()), mimetype=ZIP_TYPE, as_attachment=True,
            download_name=export._liwan_file_name(), etag=export.archive_name, last_modified=export.finished_at,
        )
        try:
            response = stream.get_response(environ=environ)
        except RequestedRangeNotSatisfiable:
            refused = error_response(416, 'range_not_satisfiable', 'the requested range is not in the file')
            refused.headers['Content-Range'] = f'bytes */{export.size_bytes}'
            return refused
        response.headers['Cache-Control'] = 'private, no-store'
        # Werkzeug says it only in the answer to a range; a client learns from the first answer that it can resume.
        response.headers['Accept-Ranges'] = 'bytes'
        start = first_byte(response)
        if request.httprequest.method == 'GET' and start is not None:
            export._liwan_log_download(start)
            body = response.response
            response.response = ClosingIterator(paced(body), body.close)
        return response
