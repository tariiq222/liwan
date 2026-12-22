# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Make the existing codes of service products satisfy the new uniqueness rule.

A service product's code is the stock column ``default_code``; two service products (archived included) may not carry
the same one when they have the same company or either is shared. Before this version stock let any code through, so:

* a code that is only whitespace becomes NULL (no code);
* of the service products that would collide, the lowest product id keeps its code and every later one is renamed
  ``<code>-<product id>`` (lengthened while that is itself used), each logged.

The column lives on both ``product_product`` and ``product_template`` (stock stores the template's from its single
variant), so both are written.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    cr.execute("UPDATE product_product SET default_code = NULL WHERE default_code IS NOT NULL AND btrim(default_code) = ''")
    cr.execute("UPDATE product_template SET default_code = NULL WHERE default_code IS NOT NULL AND btrim(default_code) = ''")
    cr.execute('SELECT p.default_code FROM product_product p JOIN product_template t ON t.id = p.product_tmpl_id WHERE t.liwan_product AND p.default_code IS NOT NULL')
    taken = {row[0] for row in cr.fetchall()}
    cr.execute(
        """
        SELECT p.id, p.product_tmpl_id, p.default_code, t.company_id
          FROM product_product p
          JOIN product_template t ON t.id = p.product_tmpl_id
         WHERE t.liwan_product AND p.default_code IS NOT NULL
         ORDER BY p.id
        """,
    )
    kept = {}  # code -> companies (None for shared) of the products that keep it
    for product_id, template_id, code, company_id in cr.fetchall():
        holders = kept.setdefault(code, set())
        if holders and (company_id is None or None in holders or company_id in holders):
            renamed = f'{code}-{product_id}'
            while renamed in taken:
                renamed += f'-{product_id}'
            taken.add(renamed)
            cr.execute('UPDATE product_product SET default_code = %s WHERE id = %s', (renamed, product_id))
            cr.execute('UPDATE product_template SET default_code = %s WHERE id = %s', (renamed, template_id))
            _logger.info('product %s: code %r was already used, renamed to %r', product_id, code, renamed)
        else:
            holders.add(company_id)
