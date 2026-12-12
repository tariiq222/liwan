# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Piped into `odoo-bin shell` on one restored tenant database before the host is rebuilt on it: refuse a database in which
any installed module (stock, OCA, LiwanOS or customer) is newer than the checkout this host runs, or has no manifest in it.
Odoo upgrades only when the manifest is higher and never downgrades. Older ones pass; the normal upgrade step raises them."""
import sys

OK_MARKER = 'RESTORED_VERSION_OK'
REFUSED_PREFIX = 'RESTORED_VERSION_REFUSED '


def parse_version(version, adapt_version):
    """The numeric components of a version as Odoo compares it (``adapt_version`` adds the series to a short one), or None."""
    if not isinstance(version, str) or not version:
        return None
    try:
        return tuple(int(part) for part in adapt_version(version).split('.'))
    except ValueError:
        return None


def refusal(env, module, adapt_version):
    """The refusal line for one installed module, or an empty string when the checkout is at least as new."""
    installed = module.latest_version or 'none'
    manifest = env['ir.module.module'].get_module_info(module.name)
    checkout = manifest.get('version') if manifest else None
    line = f'{REFUSED_PREFIX}{module.name} installed={installed} checkout={checkout or "missing"}'
    if not manifest:
        return line
    installed_parts = parse_version(module.latest_version, adapt_version)
    checkout_parts = parse_version(checkout, adapt_version)
    if installed_parts is None or checkout_parts is None or installed_parts > checkout_parts:
        return line
    return ''


def main(env):
    from odoo.modules.module import adapt_version

    installed = env['ir.module.module'].search([('state', '=', 'installed')], order='name')
    refused = [line for line in (refusal(env, module, adapt_version) for module in installed) if line]
    for line in refused:
        sys.stdout.write(f'{line}\n')
    if not refused:
        sys.stdout.write(f'{OK_MARKER}\n')
    return int(bool(refused))


if __name__ == '__main__':
    sys.exit(main(globals()['env']))  # The Odoo shell injects this tenant's environment.
