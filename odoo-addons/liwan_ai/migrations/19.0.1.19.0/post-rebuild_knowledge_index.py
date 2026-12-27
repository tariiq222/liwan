# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """The indexed text now withholds sentences with sensitive terms and carries no link or image address, so the text and
    the numbering of the existing chunks no longer match what a search resolves: the index is dropped and read again."""
    if not version:
        return
    api.Environment(cr, SUPERUSER_ID, {})['liwan.ai.knowledge.indexer']._liwan_rebuild()
