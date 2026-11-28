# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http

from odoo.addons.web.controllers.session import Session as StockSession


class Session(StockSession):
    """The stock session route the app calls only for the bus worker version, without session metadata."""

    # An empty route() keeps the stock path, type, auth and readonly; it re-exposes the override.
    @http.route()
    def get_session_info(self):
        # bus (auto-installed with web) owns the value: its ir.http.session_info() override adds
        # websocket_worker_version to the stock result, and the stock handler still touches the session.
        return {'websocket_worker_version': super().get_session_info()['websocket_worker_version']}
